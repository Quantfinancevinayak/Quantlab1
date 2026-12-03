"""Import a normalized security master from CSV without provider-specific coupling."""

import csv
import io
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import DataImport, Security

REQUIRED_COLUMNS = {"symbol", "exchange"}


def parse_security_csv(content: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise ValueError("CSV is empty or has no header row")
    reader.fieldnames = [name.strip().lower() for name in reader.fieldnames]
    missing = REQUIRED_COLUMNS - set(reader.fieldnames)
    if missing:
        raise ValueError(f"CSV is missing required columns: {', '.join(sorted(missing))}")
    parsed = []
    seen: set[tuple[str, str]] = set()
    for line_number, raw in enumerate(reader, start=2):
        row = {str(key).strip().lower(): (value.strip() if value else "") for key, value in raw.items() if key}
        if not any(row.values()):
            continue
        symbol, exchange = row.get("symbol", "").upper(), row.get("exchange", "").upper()
        if not symbol or not exchange:
            raise ValueError(f"Invalid row {line_number}: symbol and exchange must not be blank")
        key = (exchange, symbol)
        if key in seen:
            raise ValueError(f"Duplicate security {exchange}:{symbol} in CSV")
        seen.add(key)
        isin = row.get("isin", "").upper() or None
        if isin and len(isin) != 12:
            raise ValueError(f"Invalid row {line_number}: ISIN must be 12 characters")
        parsed.append(
            {
                "symbol": symbol,
                "exchange": exchange,
                "company_name": row.get("company_name") or None,
                "isin": isin,
                "instrument_type": row.get("instrument_type", "EQUITY").upper() or "EQUITY",
            }
        )
    if not parsed:
        raise ValueError("CSV contains no securities")
    return parsed


def import_security_master(session: Session, content: str, source_label: str = "CSV upload") -> DataImport:
    rows = parse_security_csv(content)
    record = DataImport(import_type="security_master", source=source_label, status="running", details={})
    session.add(record)
    session.flush()
    try:
        dialect = session.get_bind().dialect.name
        insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        if insert is None:
            raise RuntimeError(f"Upsert is not implemented for database dialect: {dialect}")
        stmt = insert(Security).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["exchange", "symbol"],
            set_={
                "company_name": stmt.excluded.company_name,
                "isin": stmt.excluded.isin,
                "instrument_type": stmt.excluded.instrument_type,
                "updated_at": stmt.excluded.updated_at,
            },
        )
        session.execute(stmt)
        record.records_seen = len(rows)
        record.records_written = len(rows)
        record.status = "succeeded"
        record.finished_at = datetime.now(timezone.utc)
        record.details = {"source": source_label}
        session.commit()
    except Exception as exc:
        session.rollback()
        record.status = "failed"
        record.finished_at = datetime.now(timezone.utc)
        record.details = {"error": str(exc)}
        session.add(record)
        session.commit()
        raise
    return record
