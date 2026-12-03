"""Validated CSV ingestion for point-in-time index membership intervals."""

import csv
import io
from datetime import date, datetime, timezone

from sqlalchemy import select, true
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import DataImport, IndexConstituent
from app.services.security_service import get_or_create_security

REQUIRED_COLUMNS = {"symbol", "index_name", "valid_from", "source"}


def parse_constituent_csv(content: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise ValueError("CSV is empty or has no header row")
    reader.fieldnames = [name.strip() for name in reader.fieldnames]
    missing = REQUIRED_COLUMNS - set(reader.fieldnames)
    if missing:
        raise ValueError(f"CSV is missing required columns: {', '.join(sorted(missing))}")

    rows: list[dict] = []
    intervals: dict[tuple[str, str], list[tuple[date, date | None]]] = {}
    for line_number, raw in enumerate(reader, start=2):
        row = {str(k).strip(): (v.strip() if v else "") for k, v in raw.items() if k}
        if not any(row.values()):
            continue
        try:
            symbol = row["symbol"].upper()
            index_name = row["index_name"].strip()
            source = row["source"].strip()
            start = date.fromisoformat(row["valid_from"])
            end = date.fromisoformat(row["valid_to"]) if row.get("valid_to") else None
            if not symbol or not index_name or not source:
                raise ValueError("symbol, index_name and source must not be blank")
            if end is not None and end < start:
                raise ValueError("valid_to must be on or after valid_from")
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Invalid row {line_number}: {exc}") from exc
        key = (symbol, index_name)
        intervals.setdefault(key, []).append((start, end))
        rows.append(
            {
                "symbol": symbol,
                "company_name": row.get("company_name") or None,
                "index_name": index_name,
                "valid_from": start,
                "valid_to": end,
                "source": source,
                "isin": row.get("isin") or None,
                "exchange": row.get("exchange") or None,
            }
        )

    for key, spans in intervals.items():
        spans.sort(key=lambda span: span[0])
        for previous, current in zip(spans, spans[1:]):
            if previous[1] is None or current[0] <= previous[1]:
                raise ValueError(f"Overlapping membership intervals for {key[0]} in {key[1]}")
    if not rows:
        raise ValueError("CSV contains no membership rows")
    return rows


def import_constituents_csv(session: Session, content: str, source_label: str = "CSV upload") -> DataImport:
    rows = parse_constituent_csv(content)
    record = DataImport(
        import_type="constituents", source=source_label, status="running", details={}
    )
    session.add(record)
    session.flush()
    try:
        membership_rows = []
        for row in rows:
            security = get_or_create_security(
                session,
                row["symbol"],
                row["company_name"],
                row["exchange"],
                row["isin"],
            )
            new_interval_covers_existing_start = (
                true()
                if row["valid_to"] is None
                else IndexConstituent.valid_from <= row["valid_to"]
            )
            overlaps = session.scalar(
                select(IndexConstituent.id)
                .where(
                    IndexConstituent.security_id == security.id,
                    IndexConstituent.index_name == row["index_name"],
                    IndexConstituent.valid_from != row["valid_from"],
                    new_interval_covers_existing_start,
                    (IndexConstituent.valid_to.is_(None))
                    | (IndexConstituent.valid_to >= row["valid_from"]),
                )
                .limit(1)
            )
            if overlaps is not None:
                raise ValueError(
                    f"Membership interval for {row['symbol']} in {row['index_name']} "
                    "overlaps an interval already stored"
                )
            membership_rows.append(
                {
                    "security_id": security.id,
                    "index_name": row["index_name"],
                    "valid_from": row["valid_from"],
                    "valid_to": row["valid_to"],
                    "data_source": row["source"],
                }
            )
        dialect = session.get_bind().dialect.name
        insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        if insert is None:
            raise RuntimeError(f"Upsert is not implemented for database dialect: {dialect}")
        stmt = insert(IndexConstituent).values(membership_rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["security_id", "index_name", "valid_from"],
            set_={"valid_to": stmt.excluded.valid_to, "data_source": stmt.excluded.data_source},
        )
        session.execute(stmt)
        record.records_seen = len(rows)
        record.records_written = len(rows)
        record.status = "succeeded"
        record.finished_at = datetime.now(timezone.utc)
        record.details = {"indices": sorted({row["index_name"] for row in rows})}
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


def constituents_on_date(session: Session, index_name: str, as_of: date) -> list[str]:
    """Return symbols active on a formation date; never infer current membership."""
    from app.models import Security

    statement = (
        select(Security.symbol)
        .join(IndexConstituent, IndexConstituent.security_id == Security.id)
        .where(
            IndexConstituent.index_name == index_name,
            IndexConstituent.valid_from <= as_of,
            (IndexConstituent.valid_to.is_(None)) | (IndexConstituent.valid_to >= as_of),
        )
        .order_by(Security.symbol)
    )
    return list(session.scalars(statement))
