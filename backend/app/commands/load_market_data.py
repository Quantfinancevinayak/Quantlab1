"""Replace the seed universe's stored market data with a five-year Upstox snapshot.

Run from ``backend/``: ``python -m app.commands.load_market_data``.
The importer validates the token and all instrument mappings before fetching. Existing
prices are retained unless every requested instrument returns data successfully.
"""

import argparse
import csv
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import sessionmaker

from app.core import get_settings
from app.data.providers import UpstoxProvider, load_upstox_instrument_keys
from app.models import CorporateAction, DataImport, DailyIndicatorSnapshot, HistoricalPrice, Security
from app.services.indicator_snapshots import rebuild_indicator_snapshots, rebuild_relative_strength_snapshots
from app.services.price_ingestion import _upsert, clean_daily_data
from app.services.security_service import get_or_create_security
from app.services.universe_service import seed_symbols

logger = logging.getLogger("quantlab.market_data_seed")
settings = get_settings()
seed_engine = create_engine(settings.direct_database_url or settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=seed_engine, autoflush=False, expire_on_commit=False)
OVERRIDES_PATH = Path(__file__).resolve().parents[2] / "data" / "universes" / "upstox_symbol_overrides.csv"


def _write_unmapped(symbols: list[str]) -> None:
    if not symbols:
        return
    OVERRIDES_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OVERRIDES_PATH.open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["seed_symbol", "trading_symbol"])
        writer.writerows((symbol, "") for symbol in symbols)


def _fetch_one(symbol: str, start: date, end: date, key: str, token: str):
    try:
        provider = UpstoxProvider(token, {symbol: key})
        bars, actions = provider.fetch_daily(symbol, start, date.fromordinal(end.toordinal() + 1))
        bars, _ = clean_daily_data(bars, actions, start, date.fromordinal(end.toordinal() + 1))
        if not bars:
            raise RuntimeError("Upstox returned no daily candles")
        return symbol, bars, None
    except Exception as exc:
        return symbol, [], str(getattr(exc, "orig", exc)).splitlines()[0][:300]


def load_universe(start: date, end: date, workers: int = 5) -> tuple[int, int]:
    if not settings.upstox_access_token:
        raise RuntimeError("Set UPSTOX_ACCESS_TOKEN in the local .env before running this importer")
    if end < start:
        raise ValueError("end date must be on or after start date")
    if workers < 1 or workers > 8:
        raise ValueError("workers must be between 1 and 8")
    symbols = ["^NSEI", *seed_symbols()]
    if len(symbols) != 499:
        raise RuntimeError(f"Expected 498 equity symbols plus Nifty 50; found {len(symbols)}")

    # Resolve and validate the full security master before touching stored prices.
    instrument_keys, unmapped = load_upstox_instrument_keys(symbols, OVERRIDES_PATH)
    if unmapped:
        _write_unmapped(unmapped)
        raise RuntimeError(
            f"{len(unmapped)} symbols have no exact Upstox instrument mapping. "
            f"Review {OVERRIDES_PATH}; fill trading_symbol only for verified renamed instruments, then rerun."
        )

    fetched: dict[str, list] = {}
    failed_symbols = 0
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {
            executor.submit(_fetch_one, symbol, start, end, instrument_keys[symbol], settings.upstox_access_token): symbol
            for symbol in symbols
        }
        for index, future in enumerate(as_completed(futures), 1):
            symbol, bars, error = future.result()
            if error:
                failed_symbols += 1
                logger.error("[%d/%d] %s failed: %s", index, len(symbols), symbol, error)
            else:
                fetched[symbol] = bars
                logger.info("[%d/%d] %s fetched %d rows", index, len(symbols), symbol, len(bars))

    # Nothing is written until every requested instrument has a usable response.
    if failed_symbols:
        logger.error("No database rows were changed; %d/%d instruments failed. Rerun to retry.", failed_symbols, len(symbols))
        return len(fetched), failed_symbols

    with SessionLocal() as session:
        try:
            securities = {symbol: get_or_create_security(session, symbol) for symbol in symbols}
            target_ids = [security.id for security in securities.values()]
            session.execute(delete(HistoricalPrice).where(HistoricalPrice.security_id.in_(target_ids)))
            session.execute(delete(CorporateAction).where(CorporateAction.security_id.in_(target_ids)))
            session.execute(delete(DailyIndicatorSnapshot).where(DailyIndicatorSnapshot.security_id.in_(target_ids)))

            price_rows = [
                {"security_id": securities[symbol].id, "date": bar.date, "open": bar.open,
                 "high": bar.high, "low": bar.low, "close": bar.close,
                 "adjusted_close": bar.adjusted_close, "volume": bar.volume, "source": "upstox"}
                for symbol, bars in fetched.items() for bar in bars
            ]
            dialect = session.get_bind().dialect.name
            insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
            if insert is None:
                raise RuntimeError(f"Upstox import is not supported for database dialect: {dialect}")
            excluded = insert(HistoricalPrice).excluded
            updates = {column: getattr(excluded, column) for column in (
                "open", "high", "low", "close", "adjusted_close", "volume", "source", "ingested_at"
            )}
            for offset in range(0, len(price_rows), 5000):
                _upsert(session, HistoricalPrice, price_rows[offset:offset + 5000], ["security_id", "date"], updates)

            rebuild_indicator_snapshots(session, target_ids)
            rebuild_relative_strength_snapshots(session)
            session.add(DataImport(
                import_type="daily_prices", source="upstox", status="succeeded",
                finished_at=datetime.now(timezone.utc),
                records_seen=len(price_rows), records_written=len(price_rows),
                details={"symbols": len(symbols), "start_date": start.isoformat(), "end_date": end.isoformat()},
            ))
            session.commit()
        except Exception:
            session.rollback()
            logger.exception("Upstox database replacement failed; transaction rolled back.")
            with SessionLocal() as failed_session:
                failed_session.add(DataImport(
                    import_type="daily_prices", source="upstox", status="failed",
                    finished_at=datetime.now(timezone.utc),
                    details={"symbols": len(symbols), "start_date": start.isoformat(), "end_date": end.isoformat(),
                             "error": "database replacement failed; see operator log"},
                ))
                failed_session.commit()
            return 0, 1
    logger.info("All %d instruments imported. Replaced target-universe history with %s through %s.", len(symbols), start, end)
    return len(symbols), 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Replace the bundled universe prices with five years of Upstox candles.")
    parser.add_argument("--start-date", type=date.fromisoformat, help="Defaults to five calendar years before end date.")
    parser.add_argument("--end-date", type=date.fromisoformat, default=date.today())
    parser.add_argument("--workers", type=int, default=5)
    args = parser.parse_args()
    try:
        start = args.start_date or args.end_date.replace(year=args.end_date.year - 5)
    except ValueError:
        start = args.end_date.replace(year=args.end_date.year - 5, day=28)
    _, failed = load_universe(start, args.end_date, args.workers)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
