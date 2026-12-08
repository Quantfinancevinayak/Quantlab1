"""Replace stored market prices with available daily data for backend/data/ticker.txt."""

import argparse
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import sessionmaker

from app.core import get_settings
from app.data.providers import DailyBar, YFinanceDownloadProvider
from app.models import CorporateAction, DataImport, DailyIndicatorSnapshot, HistoricalPrice, Security
from app.services.indicator_snapshots import rebuild_indicator_snapshots
from app.services.price_ingestion import _upsert, clean_daily_data
from app.services.security_service import get_or_create_security

logger = logging.getLogger("quantlab.market_data_seed")
settings = get_settings()
seed_engine = create_engine(settings.direct_database_url or settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=seed_engine, autoflush=False, expire_on_commit=False)
TICKER_FILE = Path(__file__).resolve().parents[2] / "data" / "ticker.txt"


def read_tickers(path: Path = TICKER_FILE) -> list[str]:
    """Read one or more Yahoo tickers per line, allowing commas and comments."""
    if not path.exists():
        raise RuntimeError(f"Ticker list does not exist: {path}")
    values = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        content = line.split("#", 1)[0].strip()
        for ticker in re.split(r"[\s,]+", content):
            if not ticker:
                continue
            symbol = ticker.strip().upper()
            if not re.fullmatch(r"[A-Z0-9.^=_&-]+", symbol):
                raise ValueError(f"Invalid ticker on line {line_number}: {symbol}")
            values.append(symbol)
    unique = list(dict.fromkeys(values))
    if not unique:
        raise RuntimeError(f"{path} is empty; add Yahoo tickers before replacing the cloud dataset")
    return unique


def _fetch_one(ticker: str) -> tuple[str, list[DailyBar], str | None]:
    try:
        bars = YFinanceDownloadProvider().fetch_max_daily(ticker)
        bars, _ = clean_daily_data(bars, [], datetime.min.date(), datetime.now().date())
        if not bars:
            return ticker, [], "Yahoo returned no usable daily OHLCV rows"
        return ticker, bars, None
    except Exception as exc:
        message = str(getattr(exc, "orig", exc)).splitlines()[0][:300]
        return ticker, [], message


def fetch_ticker_data(tickers: list[str], workers: int = 5) -> tuple[dict[str, list[DailyBar]], dict[str, str]]:
    if workers < 1 or workers > 8:
        raise ValueError("workers must be between 1 and 8")
    available: dict[str, list[DailyBar]] = {}
    failures: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_fetch_one, ticker): ticker for ticker in tickers}
        for index, future in enumerate(as_completed(futures), 1):
            ticker, bars, error = future.result()
            if error:
                failures[ticker] = error
                logger.warning("[%d/%d] %s skipped: %s", index, len(tickers), ticker, error)
            else:
                available[ticker] = bars
                logger.info("[%d/%d] %s fetched %d daily rows", index, len(tickers), ticker, len(bars))
    if not available:
        raise RuntimeError("Yahoo returned no usable ticker data; the existing cloud database was not changed")
    return available, failures


def replace_market_data(tickers: list[str], fetched: dict[str, list[DailyBar]], failures: dict[str, str]) -> int:
    """Atomically replace all cloud price/action/snapshot data with staged ticker rows."""
    if not fetched:
        raise ValueError("Refusing to replace market data with an empty download")
    if set(fetched) - set(tickers):
        raise ValueError("Downloaded symbols must come from ticker.txt")

    with SessionLocal() as session:
        try:
            securities = {ticker: get_or_create_security(session, ticker) for ticker in fetched}
            for ticker, security in securities.items():
                security.instrument_type = "INDEX" if ticker == "^NSEI" else "EQUITY"
            target_ids = [security.id for security in securities.values()]

            # These tables contain only market data and derived daily caches.
            # The transaction restores them on any failure below.
            session.execute(delete(HistoricalPrice))
            session.execute(delete(CorporateAction))
            session.execute(delete(DailyIndicatorSnapshot))

            rows = [
                {
                    "security_id": securities[ticker].id,
                    "date": bar.date,
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "adjusted_close": None,
                    "volume": bar.volume,
                    "source": "yfinance",
                }
                for ticker, bars in fetched.items()
                for bar in bars
            ]
            dialect = session.get_bind().dialect.name
            if dialect not in {"postgresql", "sqlite"}:
                raise RuntimeError(f"Yahoo replacement is not supported for database dialect: {dialect}")
            insert = pg_insert if dialect == "postgresql" else sqlite_insert
            excluded = insert(HistoricalPrice).excluded
            update_columns = {column: getattr(excluded, column) for column in
                              ("open", "high", "low", "close", "adjusted_close", "volume", "source", "ingested_at")}
            for offset in range(0, len(rows), 5000):
                _upsert(session, HistoricalPrice, rows[offset:offset + 5000], ["security_id", "date"], update_columns)

            rebuild_indicator_snapshots(session, target_ids)
            session.add(DataImport(
                import_type="daily_prices",
                source="yfinance",
                status="succeeded",
                finished_at=datetime.now(timezone.utc),
                records_seen=len(rows),
                records_written=len(rows),
                details={
                    "requested_tickers": len(tickers),
                    "available_tickers": sorted(fetched),
                    "unavailable_tickers": failures,
                    "date_range": {
                        "start": min(bar.date for bars in fetched.values() for bar in bars).isoformat(),
                        "end": max(bar.date for bars in fetched.values() for bar in bars).isoformat(),
                    },
                    "stored_columns": ["date", "open", "high", "low", "close", "volume"],
                },
            ))
            session.commit()
            return len(rows)
        except Exception:
            session.rollback()
            logger.exception("Yahoo market-data replacement failed; database transaction rolled back")
            raise


def load_ticker_file(path: Path = TICKER_FILE, workers: int = 5) -> tuple[int, int, int]:
    tickers = read_tickers(path)
    fetched, failures = fetch_ticker_data(tickers, workers)
    rows = replace_market_data(tickers, fetched, failures)
    return len(fetched), len(failures), rows


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Replace cloud market prices using Yahoo tickers from ticker.txt.")
    parser.add_argument("--ticker-file", type=Path, default=TICKER_FILE)
    parser.add_argument("--workers", type=int, default=3, help="Concurrent ticker downloads (1-8; default 3).")
    args = parser.parse_args()
    imported, skipped, rows = load_ticker_file(args.ticker_file, args.workers)
    logger.info("Replacement complete: %d tickers imported, %d unavailable, %d OHLCV rows stored.", imported, skipped, rows)


if __name__ == "__main__":
    main()
