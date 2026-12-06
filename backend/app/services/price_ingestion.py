"""Incremental daily-price ingestion with idempotent upserts."""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.data.providers import MarketDataProvider
from app.data.downloader import DataDownloader
from app.models import CorporateAction, DataImport, HistoricalPrice, Security
from app.services.indicator_snapshots import (
    rebuild_indicator_snapshots,
    rebuild_relative_strength_snapshots,
)


def clean_daily_data(bars, actions, start: date, end_exclusive: date):
    """Validate downloader output before it is written to PostgreSQL."""
    clean_bars = []
    for bar in bars:
        if not start <= bar.date < end_exclusive:
            continue
        values = (bar.open, bar.high, bar.low, bar.close)
        if any(value is not None and value <= 0 for value in values):
            continue
        if bar.high is not None and bar.low is not None and bar.high < bar.low:
            continue
        if bar.volume is not None and bar.volume < 0:
            continue
        if all(value is None for value in values):
            continue
        clean_bars.append(bar)
    clean_actions = [action for action in actions
                     if start <= action.date < end_exclusive and action.amount >= 0]
    return clean_bars, clean_actions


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
    force_range: bool = False,
) -> DataImport:
    """Fetch from the last stored date (inclusive for provider corrections).

    ``end_date`` is inclusive to callers; provider APIs receive an exclusive end.
    """
    end_date = end_date or date.today()
    last_date = session.scalar(
        select(func.max(HistoricalPrice.date)).where(HistoricalPrice.security_id == security.id)
    )
    fetch_start = start_date if force_range or last_date is None else max(start_date, last_date)
    record = DataImport(
        import_type="daily_prices", source=provider.name, status="running", details={"symbol": security.symbol}
    )
    session.add(record)
    session.flush()
    try:
        # Pipeline: provider/downloader -> cleaner -> PostgreSQL upserts.
        bars, actions = DataDownloader(provider).download_daily(
            security.symbol, fetch_start, end_date + timedelta(days=1))
        bars, actions = clean_daily_data(bars, actions, fetch_start, end_date + timedelta(days=1))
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
        price_updates = {key: getattr(pg_insert(HistoricalPrice).excluded, key) for key in (
                "open", "high", "low", "close", "adjusted_close", "volume", "source", "ingested_at"
            )} if session.get_bind().dialect.name == "postgresql" else {
                key: getattr(sqlite_insert(HistoricalPrice).excluded, key) for key in (
                    "open", "high", "low", "close", "adjusted_close", "volume", "source", "ingested_at"
                )
            }
        for offset in range(0, len(price_rows), 5000):
            _upsert(session, HistoricalPrice, price_rows[offset:offset + 5000], ["security_id", "date"], price_updates)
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
        action_updates = {key: getattr(excluded, key) for key in ("amount", "source")}
        for offset in range(0, len(action_rows), 5000):
            _upsert(session, CorporateAction, action_rows[offset:offset + 5000],
                    ["security_id", "date", "action_type"], action_updates)
        session.flush()
        rebuild_indicator_snapshots(session, [security.id])
        if security.symbol.strip().upper() == "^NSEI":
            rebuild_relative_strength_snapshots(session)
        record.records_seen = len(bars) + len(actions)
        record.records_written = len(bars) + len(actions)
        record.status = "succeeded"
        record.finished_at = datetime.now(timezone.utc)
        record.details = {
            "symbol": security.symbol,
            "requested_start": fetch_start.isoformat(),
            "requested_end": end_date.isoformat(),
            "price_rows": len(bars),
            "action_rows": len(actions),
        }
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
