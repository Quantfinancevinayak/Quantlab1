"""Build and persist fixed-default indicator snapshots from stored daily bars."""

import math
from datetime import date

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
INCREMENTAL_SNAPSHOT_WARMUP = 500


def rebuild_indicator_snapshots(
    session: Session,
    security_ids: list[int],
    changed_from: date | None = None,
) -> int:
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
        price_columns = (HistoricalPrice.date, HistoricalPrice.open, HistoricalPrice.high,
                         HistoricalPrice.low, HistoricalPrice.close, HistoricalPrice.adjusted_close,
                         HistoricalPrice.volume)
        if changed_from is None:
            bars = session.execute(
                select(*price_columns).where(HistoricalPrice.security_id == security_id)
                .order_by(HistoricalPrice.date)
            ).all()
        else:
            prior_bars = session.execute(
                select(*price_columns)
                .where(HistoricalPrice.security_id == security_id,
                       HistoricalPrice.date < changed_from)
                .order_by(HistoricalPrice.date.desc())
                # Keep one extra prior bar so first-row changes (OBV, daily
                # return) retain the price difference from the previous session.
                .limit(INCREMENTAL_SNAPSHOT_WARMUP + 1)
            ).all()
            prior_bars.reverse()
            recent_bars = session.execute(
                select(*price_columns)
                .where(HistoricalPrice.security_id == security_id,
                       HistoricalPrice.date >= changed_from)
                .order_by(HistoricalPrice.date)
            ).all()
            bars = [*prior_bars, *recent_bars]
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
        if changed_from is not None and bars[0][0] > date.min:
            baseline = session.execute(
                select(DailyIndicatorSnapshot.accumulation_distribution, DailyIndicatorSnapshot.obv)
                .where(DailyIndicatorSnapshot.security_id == security_id,
                       DailyIndicatorSnapshot.date < bars[0][0])
                .order_by(DailyIndicatorSnapshot.date.desc())
                .limit(1)
            ).first()
            if baseline is not None:
                for name, value in (("ACCUMULATION_DISTRIBUTION", baseline[0]), ("OBV", baseline[1])):
                    if value is not None:
                        feature_series[name] = feature_series[name] + float(value)
        daily_change = frame["close"].pct_change(fill_method=None)
        records = []
        for ix, (day, *_rest) in enumerate(bars):
            if changed_from is not None and day < changed_from:
                continue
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


def rebuild_relative_strength_snapshots(
    session: Session,
    period: int = 55,
    changed_from: date | None = None,
) -> int:
    """Refresh benchmark-dependent default relative-strength snapshot fields."""
    benchmark = session.scalar(select(Security).where(Security.symbol == "^NSEI"))
    if benchmark is None:
        return 0
    if changed_from is None:
        benchmark_rows = session.execute(
            select(HistoricalPrice.date, HistoricalPrice.close)
            .where(HistoricalPrice.security_id == benchmark.id)
            .order_by(HistoricalPrice.date)
        ).all()
    else:
        prior_benchmark = session.execute(
            select(HistoricalPrice.date, HistoricalPrice.close)
            .where(HistoricalPrice.security_id == benchmark.id,
                   HistoricalPrice.date < changed_from)
            .order_by(HistoricalPrice.date.desc())
            .limit(max(period, 55) + 1)
        ).all()
        prior_benchmark.reverse()
        recent_benchmark = session.execute(
            select(HistoricalPrice.date, HistoricalPrice.close)
            .where(HistoricalPrice.security_id == benchmark.id,
                   HistoricalPrice.date >= changed_from)
            .order_by(HistoricalPrice.date)
        ).all()
        benchmark_rows = [*prior_benchmark, *recent_benchmark]
    if not benchmark_rows:
        return 0
    benchmark_close = pd.Series(
        [float(close) if close is not None else float("nan") for _, close in benchmark_rows],
        index=pd.to_datetime([day for day, _ in benchmark_rows]), dtype=float,
    )
    security_ids = session.scalars(select(HistoricalPrice.security_id).where(
        HistoricalPrice.security_id != benchmark.id
    ).distinct()).all()
    dialect = session.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
    if insert is None:
        raise RuntimeError(f"Relative-strength upsert is not supported for database dialect: {dialect}")

    rows_written = 0
    for security_id in security_ids:
        if changed_from is None:
            bars = session.execute(
                select(HistoricalPrice.date, HistoricalPrice.close)
                .where(HistoricalPrice.security_id == security_id)
                .order_by(HistoricalPrice.date)
            ).all()
        else:
            prior_bars = session.execute(
                select(HistoricalPrice.date, HistoricalPrice.close)
                .where(HistoricalPrice.security_id == security_id,
                       HistoricalPrice.date < changed_from)
                .order_by(HistoricalPrice.date.desc())
                .limit(max(period, 55) + 1)
            ).all()
            prior_bars.reverse()
            recent_bars = session.execute(
                select(HistoricalPrice.date, HistoricalPrice.close)
                .where(HistoricalPrice.security_id == security_id,
                       HistoricalPrice.date >= changed_from)
                .order_by(HistoricalPrice.date)
            ).all()
            bars = [*prior_bars, *recent_bars]
        if not bars:
            continue
        dates = pd.to_datetime([day for day, _ in bars])
        closes = pd.Series(
            [float(close) if close is not None else float("nan") for _, close in bars],
            index=dates, dtype=float,
        )
        benchmark_aligned = benchmark_close.reindex(dates)
        values_by_field = {}
        for field, lookback in (("relative_strength", period), ("rs_20", 20), ("rs_55", 55)):
            values_by_field[field] = (
                closes / closes.shift(lookback)
                / (benchmark_aligned / benchmark_aligned.shift(lookback)) - 1
            )
        records = []
        for offset, day in enumerate(dates):
            if changed_from is not None and day.date() < changed_from:
                continue
            record = {"security_id": security_id, "date": day.date()}
            for field, values in values_by_field.items():
                value = values.iloc[offset]
                number = float(value) if pd.notna(value) else None
                record[field] = number if number is None or math.isfinite(number) else None
            records.append(record)
        for offset in range(0, len(records), UPSERT_BATCH_SIZE):
            stmt = insert(DailyIndicatorSnapshot).values(
                records[offset:offset + UPSERT_BATCH_SIZE]
            ).on_conflict_do_update(
                index_elements=["security_id", "date"],
                # Keep all fixed-default relative-strength fields in sync with benchmark revisions.
                set_={field: insert(DailyIndicatorSnapshot).excluded[field]
                      for field in values_by_field},
            )
            session.execute(stmt)
        rows_written += len(records)
    return rows_written
