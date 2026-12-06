"""CSV import for daily OHLCV bars followed by default indicator calculation."""

import csv
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DataImport, HistoricalPrice, Security
from app.services.indicator_snapshots import rebuild_indicator_snapshots
from app.services.security_service import get_or_create_security

REQUIRED = {"symbol", "date", "open", "high", "low", "close", "volume"}


def _number(value: str | None, field: str, line: int) -> Decimal | int | None:
    if value is None or not value.strip():
        if field in {"open", "high", "low", "close", "volume"}:
            raise ValueError(f"Row {line}: {field} is required")
        return None
    try:
        if field == "volume":
            volume = Decimal(value)
            if not volume.is_finite() or volume < 0 or volume != volume.to_integral_value():
                raise ValueError
            return int(volume)
        result = Decimal(value)
        if not result.is_finite():
            raise ValueError
        return result
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Row {line}: invalid {field} value {value!r}") from exc


def import_daily_prices_csv(session: Session, content: str, source: str = "csv_upload") -> DataImport:
    reader = csv.DictReader(StringIO(content))
    if not reader.fieldnames:
        raise ValueError("CSV file must include a header row")
    normalized = {name.strip().lower().replace(" ", "_"): name for name in reader.fieldnames if name}
    if "adj_close" in normalized and "adjusted_close" not in normalized:
        normalized["adjusted_close"] = normalized["adj_close"]
    missing = sorted(REQUIRED - set(normalized))
    if missing:
        raise ValueError(f"CSV is missing required columns: {', '.join(missing)}")
    rows = []
    security_by_symbol = {}
    seen_prices = set()
    for line, raw in enumerate(reader, start=2):
        row = {key: (raw.get(original) or "").strip() for key, original in normalized.items()}
        symbol = row.get("symbol", "").upper()
        if not symbol:
            raise ValueError(f"Row {line}: symbol is required")
        try:
            day = date.fromisoformat(row["date"])
        except ValueError as exc:
            raise ValueError(f"Row {line}: date must use YYYY-MM-DD") from exc
        security = security_by_symbol.get(symbol)
        if security is None:
            security = get_or_create_security(session, symbol)
            security_by_symbol[symbol] = security
        key = (security.id, day)
        if key in seen_prices:
            raise ValueError(f"Row {line}: duplicate price row for {symbol} on {day.isoformat()}")
        seen_prices.add(key)
        rows.append({
            "security_id": security.id, "date": day,
            "open": _number(row.get("open"), "open", line),
            "high": _number(row.get("high"), "high", line),
            "low": _number(row.get("low"), "low", line),
            "close": _number(row.get("close"), "close", line),
            "adjusted_close": _number(row.get("adjusted_close"), "adjusted_close", line),
            "volume": _number(row.get("volume"), "volume", line),
            "source": source,
        })
    if not rows:
        raise ValueError("CSV contains no price rows")

    dialect = session.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
    if insert is None:
        raise RuntimeError(f"Price CSV upsert is not supported for database dialect: {dialect}")
    for start in range(0, len(rows), 5000):
        batch = rows[start:start + 5000]
        statement = insert(HistoricalPrice).values(batch)
        excluded = statement.excluded
        session.execute(statement.on_conflict_do_update(
            index_elements=["security_id", "date"],
            set_={key: excluded[key] for key in
                  ("open", "high", "low", "close", "adjusted_close", "volume", "source")},
        ))
    snapshot_ids = [s.id for s in security_by_symbol.values()]
    if "^NSEI" in security_by_symbol:
        snapshot_ids = list(session.scalars(select(Security.id)))
    snapshot_count = rebuild_indicator_snapshots(session, snapshot_ids)
    record = DataImport(
        import_type="daily_prices_csv", source=source, status="succeeded",
        finished_at=datetime.now(timezone.utc), records_seen=len(rows), records_written=len(rows),
        details={"symbols": len(security_by_symbol), "indicator_snapshot_rows": snapshot_count,
                 "indicator_calculation_version": "default-v1"},
    )
    session.add(record)
    session.commit()
    session.refresh(record)
    return record
