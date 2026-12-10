"""Refresh the local JSON market store and synchronize its data into PostgreSQL.

The JSON files are the durable local copy. PostgreSQL remains the indexed query
store used by the existing backtest, preflight, and validation workflows.
"""

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
import json
import logging
import multiprocessing
import os
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.data.providers import DailyBar, YFinanceDownloadProvider
from app.db.session import SessionLocal
from app.models import (
    BacktestRun, DailyIndicatorSnapshot, DailyPortfolioReturn, DataImport,
    HistoricalPrice, Security,
)
from app.services.indicator_snapshots import rebuild_indicator_snapshots, rebuild_relative_strength_snapshots
from app.services.local_market_store import LocalMarketStore, merge_bars
from app.services.price_ingestion import _upsert
from app.services.security_service import get_or_create_security
from app.commands.load_market_data import read_tickers

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("quantlab.local_data_refresh")
TICKER_FILE = Path(__file__).resolve().parents[2] / "data" / "ticker.txt"
STORE_PATH = Path(os.getenv("MARKET_DATA_DIR", str(Path(__file__).resolve().parents[2] / "data" / "market")))
WORKERS = max(1, min(int(os.getenv("MARKET_DATA_DOWNLOAD_WORKERS", "3")), 8))


def _valid_bars(bars: list[DailyBar], ticker: str | None = None) -> tuple[list[DailyBar], int]:
    valid = []
    rejected = 0
    seen: set[date] = set()
    for bar in sorted(bars, key=lambda item: item.date):
        prices = (bar.open, bar.high, bar.low, bar.close)
        if bar.date in seen or any(value is None or value <= 0 for value in prices):
            rejected += 1
            continue
        if (bar.high < bar.low or bar.high < max(bar.open, bar.close)
                or bar.low > min(bar.open, bar.close)
                or (bar.volume is not None and bar.volume < 0)):
            rejected += 1
            continue
        seen.add(bar.date)
        valid.append(bar)
    if ticker == "^NSEI":
        # Older imports can contain a smoothly changing but mis-scaled series
        # around 10–100. Actual Nifty 50 closes have been above 1,000 throughout
        # the available daily history. Filter that bad scale first, then reject
        # isolated spikes that pass the ordinary OHLC checks.
        scaled_valid = [bar for bar in valid if bar.close is not None and bar.close >= 1000]
        rejected += len(valid) - len(scaled_valid)
        valid = scaled_valid
        benchmark = []
        previous_close = None
        for bar in valid:
            ratio = float(bar.close / previous_close) if previous_close is not None else 1.0
            if previous_close is not None and not 0.7 <= ratio <= 1.3:
                rejected += 1
                continue
            benchmark.append(bar)
            previous_close = bar.close
        valid = benchmark
    return valid, rejected


def _fetch(ticker: str, store: LocalMarketStore) -> tuple[str, list[DailyBar], list[DailyBar], str | None, str]:
    existing = store.read(ticker)
    last_saved_date = existing[-1].date if existing else None
    try:
        provider = YFinanceDownloadProvider()
        if last_saved_date is None:
            return ticker, existing, provider.fetch_max_daily(ticker), None, "initial_max"
        if ticker == "^NSEI" and existing[-1].close is not None and existing[-1].close < 1000:
            # Earlier imports may contain a mis-scaled Nifty series. An overlap
            # cannot repair its baseline, so replace it from Yahoo's max history.
            return ticker, existing, provider.fetch_max_daily(ticker), None, "benchmark_repair_max"
        # Include a short overlap so Yahoo corrections to the latest sessions
        # are picked up without downloading years of history again.
        start = max(date.min, last_saved_date - timedelta(days=7))
        bars = provider.fetch_daily(ticker, start, date.today() + timedelta(days=1))
        return ticker, existing, bars, None, f"incremental_from_{start.isoformat()}"
    except Exception as exc:
        mode = "initial_max" if last_saved_date is None else "incremental"
        return ticker, existing, [], str(getattr(exc, "orig", exc)).splitlines()[0][:300], mode


def _sync_symbol(session, ticker: str, bars: list[DailyBar], changed: list[DailyBar],
                 expected_existing_count: int, removed_dates: set[date] | None = None
                 ) -> tuple[int, int | None, date | None]:
    security = get_or_create_security(session, ticker)
    security.instrument_type = "INDEX" if ticker.startswith("^") else "EQUITY"
    removed_dates = removed_dates or set()
    changed_by_date = {bar.date: bar for bar in changed}
    stored_count = session.scalar(select(func.count(HistoricalPrice.id)).where(
        HistoricalPrice.security_id == security.id
    )) or 0
    database_in_sync = stored_count == expected_existing_count
    if removed_dates:
        session.execute(delete(HistoricalPrice).where(
            HistoricalPrice.security_id == security.id,
            HistoricalPrice.date.in_(removed_dates),
        ))
        session.execute(delete(DailyIndicatorSnapshot).where(
            DailyIndicatorSnapshot.security_id == security.id,
            DailyIndicatorSnapshot.date.in_(removed_dates),
        ))
    if not database_in_sync:
        # Repair a database that was reset or only partially synchronized from
        # JSON. On the normal daily path this full date scan is skipped.
        known_dates = set(session.scalars(select(HistoricalPrice.date).where(
            HistoricalPrice.security_id == security.id
        )))
        missing = [bar for bar in bars if bar.date not in known_dates]
    else:
        missing = []
    # A changed row can also be missing from a recreated/partial DB, so combine
    # by date before the upsert (PostgreSQL rejects duplicate conflict keys in
    # one INSERT statement).
    to_write_by_date = {bar.date: bar for bar in missing}
    to_write_by_date.update(changed_by_date)
    to_write = list(to_write_by_date.values())
    rows = [{
        "security_id": security.id, "date": bar.date,
        "open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close,
        "adjusted_close": bar.adjusted_close, "volume": bar.volume, "source": "yfinance-json",
    } for bar in to_write]
    if rows:
        dialect = session.get_bind().dialect.name
        insert = pg_insert if dialect == "postgresql" else sqlite_insert if dialect == "sqlite" else None
        if insert is None:
            raise RuntimeError(f"Market JSON sync does not support database dialect: {dialect}")
        excluded = insert(HistoricalPrice).excluded
        updates = {column: getattr(excluded, column) for column in
                   ("open", "high", "low", "close", "adjusted_close", "volume", "source", "ingested_at")}
        for offset in range(0, len(rows), 5000):
            _upsert(session, HistoricalPrice, rows[offset:offset + 5000], ["security_id", "date"], updates)
    price_count = session.scalar(select(func.count(HistoricalPrice.id)).where(
        HistoricalPrice.security_id == security.id
    )) or 0
    snapshot_count = session.scalar(select(func.count()).select_from(DailyIndicatorSnapshot).where(
        DailyIndicatorSnapshot.security_id == security.id
    )) or 0
    needs_snapshot = bool(rows or removed_dates) or snapshot_count != price_count
    snapshots_in_sync = snapshot_count == expected_existing_count
    changed_from = (
        min([*changed_by_date, *removed_dates])
        if database_in_sync and snapshots_in_sync and (rows or removed_dates)
        and (changed_by_date or removed_dates) else None
    )
    return len(rows), security.id if needs_snapshot else None, changed_from


def _rebuild_one_snapshot(task: tuple[int, date | None]) -> int:
    security_id, changed_from = task
    with SessionLocal.begin() as session:
        return rebuild_indicator_snapshots(session, [security_id], changed_from=changed_from)


def _repair_saved_benchmark_curves() -> int:
    """Recalculate persisted Nifty curves after replacing corrupt index history."""
    import pandas as pd

    with SessionLocal.begin() as session:
        benchmark = session.scalar(select(Security).where(Security.symbol == "^NSEI"))
        if benchmark is None:
            return 0
        benchmark_rows = session.execute(select(
            HistoricalPrice.date, HistoricalPrice.close
        ).where(HistoricalPrice.security_id == benchmark.id).order_by(HistoricalPrice.date)).all()
        closes = pd.Series(
            [float(close) for _, close in benchmark_rows],
            index=pd.to_datetime([day for day, _ in benchmark_rows]), dtype=float,
        )
        updated = 0
        for run in session.scalars(select(BacktestRun).order_by(BacktestRun.id)):
            rows = session.scalars(select(DailyPortfolioReturn).where(
                DailyPortfolioReturn.backtest_run_id == run.id,
                DailyPortfolioReturn.benchmark_value.is_not(None),
            ).order_by(DailyPortfolioReturn.date)).all()
            if not rows:
                continue
            dates = pd.to_datetime([row.date for row in rows])
            aligned = closes.reindex(dates).ffill()
            valid = aligned.dropna()
            if valid.empty:
                continue
            benchmark_values = float(run.initial_capital) * aligned / float(valid.iloc[0])
            benchmark_returns = benchmark_values.pct_change(fill_method=None)
            benchmark_returns.loc[valid.index[0]] = 0.0
            for row, value, daily_return in zip(rows, benchmark_values, benchmark_returns):
                row.benchmark_value = float(value) if pd.notna(value) else None
                row.benchmark_return = float(daily_return) if pd.notna(daily_return) else None
                updated += 1
    return updated


def refresh(ticker_file: Path = TICKER_FILE, store_path: Path = STORE_PATH,
            workers: int = WORKERS) -> dict:
    if workers < 1 or workers > 8:
        raise ValueError("workers must be between 1 and 8")
    tickers = read_tickers(ticker_file)
    store = LocalMarketStore(store_path)
    failures: dict[str, str] = {}
    update_modes: dict[str, str] = {}
    download_warnings: list[str] = []
    rejected_by_symbol: dict[str, int] = {}
    downloaded_rows = 0
    rows_written = 0
    snapshots_rebuilt = 0
    coverage: dict[str, dict] = {}
    benchmark_changed = False
    benchmark_changed_from: date | None = None
    benchmark_history_repaired = False
    snapshot_security_ids: dict[int, date | None] = {}
    now = datetime.now(timezone.utc).isoformat()
    # Initialize yfinance's shared timezone cache once before concurrent fetches.
    import yfinance as yf
    store.root.mkdir(parents=True, exist_ok=True)
    configure_tz_cache = getattr(yf, "set_tz_cache_location", None)
    if configure_tz_cache is not None:
        configure_tz_cache(str(store.root / ".yfinance_cache"))
    batch_size = workers * 4
    with ThreadPoolExecutor(max_workers=workers) as executor:
        completed = 0
        for offset in range(0, len(tickers), batch_size):
            batch = tickers[offset:offset + batch_size]
            futures = {executor.submit(_fetch, ticker, store): ticker for ticker in batch}
            for future in as_completed(futures):
                ticker, existing, bars, error, mode = future.result()
                completed += 1
                update_modes[ticker] = mode
                if error:
                    failures[ticker] = error
                elif not bars and existing:
                    download_warnings.append(
                        f"{ticker}: Yahoo returned no rows for its incremental update; retained cached prices"
                    )
                clean_download, rejected = _valid_bars(bars)
                downloaded_rows += len(clean_download)
                repair_nifty_history = (
                    ticker == "^NSEI" and mode == "benchmark_repair_max"
                    and bool(clean_download) and clean_download[-1].close is not None
                    and clean_download[-1].close >= 1000
                )
                removed_dates: set[date] = set()
                if repair_nifty_history:
                    benchmark_history_repaired = True
                    merged, rejected_existing = _valid_bars(clean_download, ticker)
                    rejected += rejected_existing
                    new_by_date = {bar.date: bar for bar in merged}
                    existing_by_date = {bar.date: bar for bar in existing}
                    changed = [bar for bar in merged if existing_by_date.get(bar.date) != bar]
                    removed_dates = set(existing_by_date) - set(new_by_date)
                else:
                    candidate, downloaded_changes = merge_bars(existing, clean_download)
                if ticker == "^NSEI" and not repair_nifty_history:
                    merged, rejected_existing = _valid_bars(candidate, ticker)
                    rejected += rejected_existing
                    valid_dates = {bar.date for bar in merged}
                    existing_by_date = {bar.date: bar for bar in existing}
                    changed = [bar for bar in merged if existing_by_date.get(bar.date) != bar]
                    removed_dates = set(existing_by_date) - valid_dates
                elif not repair_nifty_history:
                    merged, changed = candidate, downloaded_changes
                rejected_by_symbol[ticker] = rejected
                if merged:
                    # Checkpoint each completed symbol. An interrupted first run
                    # resumes incrementally instead of repeating every full download.
                    if changed or removed_dates or not existing:
                        store.write(ticker, merged, now)
                    with SessionLocal.begin() as session:
                        rows, snapshot_id, changed_from = _sync_symbol(
                            session, ticker, merged, changed,
                            expected_existing_count=len(existing),
                            removed_dates=removed_dates,
                        )
                        rows_written += rows
                    if snapshot_id is not None:
                        snapshot_security_ids[snapshot_id] = changed_from
                    last_date = merged[-1].date
                    coverage[ticker] = {
                        "first_date": merged[0].date.isoformat(),
                        "last_date": last_date.isoformat(),
                        "rows": len(merged),
                        "stale_calendar_days": max(0, (date.today() - last_date).days),
                    }
                    if ticker == "^NSEI" and (changed or removed_dates):
                        benchmark_changed = True
                        changed_dates = [bar.date for bar in changed]
                        benchmark_changed_from = min([
                            *(changed_dates), *removed_dates,
                            *([benchmark_changed_from] if benchmark_changed_from else []),
                        ])
                else:
                    failures.setdefault(ticker, "no valid daily bars returned and no cached history exists")
                logger.info("Updated %s/%s: %s (%s rows, %s)", completed, len(tickers), ticker, len(bars), mode)
            # Futures retain their results until released; keep only a small
            # bounded batch in memory on laptops with modest RAM.
            futures.clear()

    if not coverage:
        raise RuntimeError("No usable prices in Yahoo responses or local JSON cache; refresh aborted")

    if snapshot_security_ids:
        logger.info("Rebuilding indicators for %d symbols", len(snapshot_security_ids))
        snapshot_workers = min(workers, 2)
        with ProcessPoolExecutor(
            max_workers=snapshot_workers,
            mp_context=multiprocessing.get_context("spawn"),
        ) as executor:
            futures = [executor.submit(_rebuild_one_snapshot, (security_id, snapshot_security_ids[security_id]))
                       for security_id in sorted(snapshot_security_ids)]
            for completed, future in enumerate(as_completed(futures), 1):
                snapshots_rebuilt += future.result()
                logger.info("Indicator snapshots rebuilt for %d/%d symbols",
                            completed, len(snapshot_security_ids))

    if benchmark_changed:
        with SessionLocal.begin() as session:
            rebuild_relative_strength_snapshots(session, changed_from=benchmark_changed_from)
    if benchmark_changed:
        updated_curve_rows = _repair_saved_benchmark_curves()
        logger.info("Recalculated Nifty benchmark values for %d saved equity rows", updated_curve_rows)
    coverage_warnings = [
        f"{ticker} latest price is {detail['stale_calendar_days']} calendar days old"
        for ticker, detail in coverage.items() if detail["stale_calendar_days"] > 5
    ]
    with SessionLocal.begin() as session:
        summary = {
            "requested_tickers": len(tickers), "available_tickers": len(coverage),
            "failed_tickers": failures, "rejected_rows": rejected_by_symbol,
            "rows_downloaded": downloaded_rows, "rows_synchronized": rows_written,
            "indicator_snapshot_rows_rebuilt": snapshots_rebuilt,
            "initial_downloads": sum(mode == "initial_max" for mode in update_modes.values()),
            "incremental_downloads": sum(mode.startswith("incremental") for mode in update_modes.values()),
            "update_modes": update_modes, "updated_at": now,
            "coverage": coverage, "warnings": [*coverage_warnings, *download_warnings],
            "last_price_date": max(item["last_date"] for item in coverage.values()),
        }
        session.add(DataImport(
            import_type="json_daily_prices", source="yfinance", status="partial" if failures else "succeeded",
            records_seen=downloaded_rows, records_written=rows_written,
            finished_at=datetime.now(timezone.utc), details=summary,
        ))

    store.root.mkdir(parents=True, exist_ok=True)
    manifest_path = store.root / "manifest.json"
    temporary_manifest = manifest_path.with_suffix(".json.tmp")
    temporary_manifest.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temporary_manifest, manifest_path)
    logger.info("Local price refresh complete: %s", summary)
    return summary


if __name__ == "__main__":
    refresh()
