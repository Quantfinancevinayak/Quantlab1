"""Incremental daily-price ingestion with idempotent upserts."""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.data.providers import MarketDataProvider
from app.models import CorporateAction, DataImport, HistoricalPrice, Security


def _upsert(session: Session, model: type, rows: list[dict], conflict: list[str], updates: dict) -> None:
    if not rows:
        return
    dialect = session.get_bind().dialect.name
    insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
    if insert is None:
        raise RuntimeError(f"Upsert is not implemented for database dialect: {dialect}")
    stmt = insert(model).values(rows).on_conflict_do_update(index_elements=conflict, set_=updates)
    session.execute(stmt)


def update_security_prices(
    session: Session,
    security: Security,
    provider: MarketDataProvider,
    start_date: date = date(2010, 1, 1),
    end_date: date | None = None,
) -> DataImport:
    """Fetch from the last stored date (inclusive for provider corrections).

    ``end_date`` is inclusive to callers; provider APIs receive an exclusive end.
    """
    end_date = end_date or date.today()
    last_date = session.scalar(
        select(func.max(HistoricalPrice.date)).where(HistoricalPrice.security_id == security.id)
    )
    fetch_start = max(start_date, last_date) if last_date else start_date
    record = DataImport(
        import_type="daily_prices", source=provider.name, status="running", details={"symbol": security.symbol}
    )
    session.add(record)
    session.flush()
    try:
        bars, actions = provider.fetch_daily(security.symbol, fetch_start, end_date + timedelta(days=1))
        price_rows = [
            {
                "security_id": security.id,
                "date": bar.date,
                "open": bar.open,
                "high": bar.high,
                "low": bar.low,
                "close": bar.close,
                "adjusted_close": bar.adjusted_close,
                "volume": bar.volume,
                "source": provider.name,
            }
            for bar in bars
        ]
        _upsert(
            session,
            HistoricalPrice,
            price_rows,
            ["security_id", "date"],
            {key: getattr(pg_insert(HistoricalPrice).excluded, key) for key in (
                "open", "high", "low", "close", "adjusted_close", "volume", "source", "ingested_at"
            )} if session.get_bind().dialect.name == "postgresql" else {
                key: getattr(sqlite_insert(HistoricalPrice).excluded, key) for key in (
                    "open", "high", "low", "close", "adjusted_close", "volume", "source", "ingested_at"
                )
            },
        )
        action_rows = [
            {
                "security_id": security.id,
                "date": action.date,
                "action_type": action.action_type,
                "amount": action.amount,
                "source": provider.name,
            }
            for action in actions
        ]
        excluded = pg_insert(CorporateAction).excluded if session.get_bind().dialect.name == "postgresql" else sqlite_insert(CorporateAction).excluded
        _upsert(
            session,
            CorporateAction,
            action_rows,
            ["security_id", "date", "action_type"],
            {key: getattr(excluded, key) for key in ("amount", "source")},
        )
        record.records_seen = len(bars) + len(actions)
        record.records_written = len(bars) + len(actions)
        record.status = "succeeded"
        record.finished_at = datetime.now(timezone.utc)
        record.details = {"symbol": security.symbol, "price_rows": len(bars), "action_rows": len(actions)}
        session.commit()
    except Exception as exc:
        session.rollback()
        record.status = "failed"
        record.finished_at = datetime.now(timezone.utc)
        record.details = {"symbol": security.symbol, "error": str(exc)}
        session.add(record)
        session.commit()
        raise
    return record
