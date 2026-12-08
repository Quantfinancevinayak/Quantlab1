"""Build and persist fixed-default indicator snapshots from stored daily bars."""

import math

import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import DailyIndicatorSnapshot, HistoricalPrice, Security
from app.research.indicators import INDICATORS, IndicatorEngine

# Snapshot rows have a fixed ~38 columns. 1,000 rows remain below PostgreSQL's
# bind parameter limit and cuts round trips substantially for full-history seeds.
UPSERT_BATCH_SIZE = 1000


def rebuild_indicator_snapshots(session: Session, security_ids: list[int]) -> int:
    if not security_ids:
        return 0
    benchmark = session.scalar(select(Security).where(Security.symbol == "^NSEI"))
    benchmark_close = None
    if benchmark is not None:
        benchmark_rows = session.execute(
            select(HistoricalPrice.date, HistoricalPrice.close)
            .where(HistoricalPrice.security_id == benchmark.id)
            .order_by(HistoricalPrice.date)
        ).all()
        if benchmark_rows:
            benchmark_close = pd.Series(
                [float(close) if close is not None else float("nan") for _, close in benchmark_rows],
                index=pd.to_datetime([day for day, _ in benchmark_rows]), dtype=float,
            )

    rows_written = 0
    engine = IndicatorEngine()
    for security_id in security_ids:
        bars = session.execute(
            select(HistoricalPrice.date, HistoricalPrice.open, HistoricalPrice.high,
                   HistoricalPrice.low, HistoricalPrice.close, HistoricalPrice.adjusted_close,
                   HistoricalPrice.volume)
            .where(HistoricalPrice.security_id == security_id)
            .order_by(HistoricalPrice.date)
        ).all()
        if not bars:
            continue
        frame = pd.DataFrame(
            [{"open": o, "high": h, "low": l, "close": c,
              "adjusted_close": a, "volume": v}
             for _, o, h, l, c, a, v in bars],
            index=pd.to_datetime([day for day, *_ in bars]),
        ).apply(pd.to_numeric, errors="coerce")
        feature_series = {}
        for name, (_, defaults) in INDICATORS.items():
            try:
                feature_series[name] = engine.calculate(frame, name, defaults, benchmark_close)
            except ValueError as exc:
                # Relative strength is the only registry member needing a separate benchmark.
                if name in {"RELATIVE_STRENGTH", "RS_20", "RS_55"} and benchmark_close is None:
                    feature_series[name] = pd.Series(float("nan"), index=frame.index)
                else:
                    raise ValueError(f"Cannot calculate {name} for security id {security_id}: {exc}") from exc
        daily_change = frame["close"].pct_change(fill_method=None)
        records = []
        for ix, (day, *_rest) in enumerate(bars):
            values = {name: bars[ix][position] for position, name in
                      ((1, "open"), (2, "high"), (3, "low"), (4, "close"),
                       (5, "adjusted_close"), (6, "volume"))}
            values["daily_return"] = float(daily_change.iloc[ix]) if pd.notna(daily_change.iloc[ix]) else None
            for name, series in feature_series.items():
                value = series.iloc[ix]
                number = float(value) if pd.notna(value) else None
                values[name.lower()] = number if number is None or math.isfinite(number) else None
            records.append({"security_id": security_id, "date": day,
                            "calculation_version": "default-v1", **values})
        dialect = session.get_bind().dialect.name
        insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        if insert is None:
            raise RuntimeError(f"Indicator snapshot upsert is not supported for database dialect: {dialect}")
        updates = {key: insert(DailyIndicatorSnapshot).excluded[key]
                   for key in (*values.keys(), "calculation_version")}
        for offset in range(0, len(records), UPSERT_BATCH_SIZE):
            stmt = insert(DailyIndicatorSnapshot).values(
                records[offset:offset + UPSERT_BATCH_SIZE]
            ).on_conflict_do_update(
                index_elements=["security_id", "date"], set_=updates,
            )
            session.execute(stmt)
        rows_written += len(records)
    return rows_written


def rebuild_relative_strength_snapshots(session: Session, period: int = 55) -> int:
    """Refresh only the benchmark-dependent snapshot field across stored securities."""
    benchmark = session.scalar(select(Security).where(Security.symbol == "^NSEI"))
    if benchmark is None:
        return 0
    benchmark_rows = session.execute(
        select(HistoricalPrice.date, HistoricalPrice.close)
        .where(HistoricalPrice.security_id == benchmark.id)
        .order_by(HistoricalPrice.date)
    ).all()
    if not benchmark_rows:
        return 0
    benchmark_close = pd.Series(
        [float(close) if close is not None else float("nan") for _, close in benchmark_rows],
        index=pd.to_datetime([day for day, _ in benchmark_rows]), dtype=float,
    )
    security_ids = session.scalars(select(HistoricalPrice.security_id).where(
        HistoricalPrice.security_id != benchmark.id
    ).distinct())
    dialect = session.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
    if insert is None:
        raise RuntimeError(f"Relative-strength upsert is not supported for database dialect: {dialect}")

    rows_written = 0
    for security_id in security_ids:
        bars = session.execute(
            select(HistoricalPrice.date, HistoricalPrice.close)
            .where(HistoricalPrice.security_id == security_id)
            .order_by(HistoricalPrice.date)
        ).all()
        if not bars:
            continue
        dates = pd.to_datetime([day for day, _ in bars])
        closes = pd.Series(
            [float(close) if close is not None else float("nan") for _, close in bars],
            index=dates, dtype=float,
        )
        benchmark_aligned = benchmark_close.reindex(dates)
        relative = closes / closes.shift(period) / (benchmark_aligned / benchmark_aligned.shift(period)) - 1
        records = []
        for day, value in relative.items():
            number = float(value) if pd.notna(value) else None
            records.append({"security_id": security_id, "date": day.date(),
                            "relative_strength": number if number is None or math.isfinite(number) else None})
        for offset in range(0, len(records), UPSERT_BATCH_SIZE):
            stmt = insert(DailyIndicatorSnapshot).values(
                records[offset:offset + UPSERT_BATCH_SIZE]
            ).on_conflict_do_update(
                index_elements=["security_id", "date"],
                set_={"relative_strength": insert(DailyIndicatorSnapshot).excluded.relative_strength},
            )
            session.execute(stmt)
        rows_written += len(records)
    return rows_written
