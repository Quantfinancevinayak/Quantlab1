"""Market-data providers for database-backed research imports."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import logging
import gzip
import json
import time
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

import pandas as pd

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DailyBar:
    date: date
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal | None
    adjusted_close: Decimal | None
    volume: int | None


@dataclass(frozen=True)
class Action:
    date: date
    action_type: str
    amount: Decimal


class MarketDataProvider(Protocol):
    name: str

    def fetch_daily(self, symbol: str, start: date, end_exclusive: date) -> tuple[list[DailyBar], list[Action]]: ...


def _decimal(value: object) -> Decimal | None:
    # yfinance can return duplicate field columns for certain symbols, making
    # row.get("Close") a Series instead of a scalar. Pick the first non-null value.
    if isinstance(value, (pd.Series, pd.DataFrame)):
        flattened = value.to_numpy().reshape(-1)
        value = next((item for item in flattened if item is not None and not pd.isna(item)), None)
    if value is None or pd.isna(value):
        return None
    return Decimal(str(value))


class YFinanceProvider:
    """Fetch OHLC with auto adjustment disabled, adjusted close, and corporate actions.

    yfinance may still express older OHLC bars on a later split-adjusted share basis;
    the backtest engine can reconstruct the historical nominal basis from split events.
    """

    name = "yfinance"

    def fetch_daily(self, symbol: str, start: date, end_exclusive: date) -> tuple[list[DailyBar], list[Action]]:
        import yfinance as yf

        frame = pd.DataFrame()
        for attempt in range(4):
            try:
                frame = yf.Ticker(symbol).history(
                    start=start.isoformat(),
                    end=end_exclusive.isoformat(),
                    interval="1d",
                    auto_adjust=False,
                    actions=True,
                )
                if not frame.empty:
                    break
            except Exception as exc:
                logger.warning("yfinance attempt %d/4 failed for %s: %s", attempt + 1, symbol, exc)
            if attempt < 3:
                time.sleep(2 ** attempt)
        bars: list[DailyBar] = []
        actions: list[Action] = []
        if frame.empty:
            return bars, actions

        for timestamp, row in frame.iterrows():
            day = timestamp.date()
            bars.append(
                DailyBar(
                    date=day,
                    open=_decimal(row.get("Open")),
                    high=_decimal(row.get("High")),
                    low=_decimal(row.get("Low")),
                    close=_decimal(row.get("Close")),
                    adjusted_close=_decimal(row.get("Adj Close")),
                    volume=int(row["Volume"]) if not pd.isna(row.get("Volume")) else None,
                )
            )
            dividend = _decimal(row.get("Dividends"))
            split = _decimal(row.get("Stock Splits"))
            if dividend is not None and dividend != 0:
                actions.append(Action(day, "DIVIDEND", dividend))
            if split is not None and split != 0:
                actions.append(Action(day, "SPLIT", split))
        return bars, actions


class YFinanceDownloadProvider:
    """Download full initial history or a bounded daily-price update from Yahoo."""

    name = "yfinance"

    def fetch_max_daily(self, ticker: str) -> list[DailyBar]:
        return self._download(ticker, period="max")

    def fetch_daily(self, ticker: str, start: date, end_exclusive: date) -> list[DailyBar]:
        if end_exclusive <= start:
            return []
        return self._download(
            ticker, start=start.isoformat(), end=end_exclusive.isoformat()
        )

    def _download(self, ticker: str, **date_range) -> list[DailyBar]:
        import yfinance as yf

        # Use the caller's requested max-history download; Yahoo may return partial
        # data or raise for a delisted/unknown symbol, which the importer records.
        import warnings

        frame = pd.DataFrame()
        for attempt in range(3):
            try:
                with warnings.catch_warnings():
                    # Keep long multi-ticker seed logs readable; these originate in the
                    # installed yfinance/pandas versions and do not affect downloaded rows.
                    warnings.simplefilter("ignore")
                    frame = yf.download(
                        ticker, **date_range, interval="1d", auto_adjust=False,
                        progress=False, threads=False, timeout=30,
                    )
                if frame is not None and not frame.empty:
                    break
            except Exception:
                if attempt == 2:
                    raise
            if attempt < 2:
                time.sleep(1 + attempt)
        if frame is None or frame.empty:
            return []

        fields = {"open", "high", "low", "close", "adj close", "adj_close", "volume"}
        if isinstance(frame.columns, pd.MultiIndex):
            flattened = []
            for column in frame.columns:
                parts = column if isinstance(column, tuple) else (column,)
                match = next((str(part).strip().lower() for part in parts
                              if str(part).strip().lower() in fields), None)
                flattened.append(match or str(parts[0]).strip().lower())
            frame.columns = flattened
        else:
            frame.columns = [str(column).strip().lower() for column in frame.columns]
        frame.columns = ["adj_close" if column == "adj close" else column for column in frame.columns]

        bars = []
        for timestamp, row in frame.iterrows():
            day = timestamp.date() if hasattr(timestamp, "date") else pd.Timestamp(timestamp).date()
            close = _decimal(row.get("close"))
            if close is None:
                continue
            volume = _decimal(row.get("volume"))
            bars.append(DailyBar(
                date=day,
                open=_decimal(row.get("open")),
                high=_decimal(row.get("high")),
                low=_decimal(row.get("low")),
                close=close,
                adjusted_close=_decimal(row.get("adj_close")),
                volume=int(volume) if volume is not None else None,
            ))
        bars.sort(key=lambda bar: bar.date)
        return bars


class UpstoxProvider:
    """Fetch daily candles from Upstox V3 using a resolved NSE instrument key."""

    name = "upstox"
    candle_url = "https://api.upstox.com/v3/historical-candle/{key}/days/1/{end}/{start}"

    def __init__(self, access_token: str, instrument_keys: dict[str, str]) -> None:
        self.access_token = access_token.strip()
        self.instrument_keys = instrument_keys
        if not self.access_token:
            raise ValueError("UPSTOX_ACCESS_TOKEN is not configured")

    def fetch_daily(self, symbol: str, start: date, end_exclusive: date) -> tuple[list[DailyBar], list[Action]]:
        instrument_key = self.instrument_keys.get(symbol.upper())
        if not instrument_key:
            raise ValueError(f"No Upstox instrument key mapped for {symbol}")
        # Upstox's end date is inclusive. The ingestion contract is exclusive.
        end = end_exclusive.fromordinal(end_exclusive.toordinal() - 1)
        url = self.candle_url.format(
            key=quote(instrument_key, safe=""), end=end.isoformat(), start=start.isoformat()
        )
        request = Request(url, headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {self.access_token}",
        })
        for attempt in range(4):
            try:
                with urlopen(request, timeout=45) as response:
                    body = json.loads(response.read())
                if body.get("status") != "success":
                    raise RuntimeError(f"Upstox returned status {body.get('status', 'unknown')} for {symbol}")
                candles = body.get("data", {}).get("candles", [])
                bars = [DailyBar(
                    date=date.fromisoformat(str(candle[0])[:10]),
                    open=_decimal(candle[1]), high=_decimal(candle[2]), low=_decimal(candle[3]),
                    close=_decimal(candle[4]), adjusted_close=_decimal(candle[4]),
                    volume=int(candle[5]) if candle[5] is not None else None,
                ) for candle in candles]
                bars.sort(key=lambda bar: bar.date)
                return bars, []
            except HTTPError as exc:
                if exc.code not in (429, 500, 502, 503, 504) or attempt == 3:
                    # Never include request headers or token in an error.
                    raise RuntimeError(f"Upstox request failed for {symbol} (HTTP {exc.code})") from None
                time.sleep(min(2 ** attempt, 8))
            except (URLError, TimeoutError) as exc:
                if attempt == 3:
                    raise RuntimeError(f"Upstox connection failed for {symbol}: {exc.reason if isinstance(exc, URLError) else 'timeout'}") from None
                time.sleep(min(2 ** attempt, 8))
        return [], []


def load_upstox_instrument_keys(
    symbols: list[str], overrides_path=None, instrument_master_path=None
) -> tuple[dict[str, str], list[str]]:
    """Resolve NSE cash instruments from the compact map, supplied master, or Upstox master."""
    import csv
    from pathlib import Path

    map_path = Path(__file__).resolve().parents[2] / "data" / "universes" / "upstox_instrument_map.csv"
    master_path = Path(instrument_master_path) if instrument_master_path else None
    if master_path:
        instruments = json.loads(master_path.read_text(encoding="utf-8"))
    elif map_path.exists():
        with map_path.open(newline="", encoding="utf-8") as file:
            cached = list(csv.DictReader(file))
        requested = {symbol.upper() for symbol in symbols}
        keys = {
            row["seed_symbol"].strip().upper(): row["instrument_key"].strip()
            for row in cached
            if row.get("seed_symbol", "").strip().upper() in requested
            and row.get("instrument_key", "").strip()
            and row.get("instrument_type") in {"EQ", "INDEX"}
        }
        by_trading_symbol: dict[str, list[dict]] = {}
        for row in cached:
            if row.get("segment") == "NSE_EQ" and row.get("instrument_type") == "EQ":
                by_trading_symbol.setdefault(row.get("trading_symbol", "").strip().upper(), []).append(row)
        aliases_path = Path(overrides_path) if overrides_path else Path(__file__).resolve().parents[2] / "data" / "universes" / "upstox_symbol_overrides.csv"
        if aliases_path.exists():
            with aliases_path.open(newline="", encoding="utf-8") as file:
                for alias in csv.DictReader(file):
                    seed_symbol = alias.get("seed_symbol", "").strip().upper()
                    trading_symbol = alias.get("trading_symbol", "").strip().upper().removesuffix(".NS")
                    matches = by_trading_symbol.get(trading_symbol, [])
                    if seed_symbol in requested and len(matches) == 1:
                        keys[seed_symbol] = matches[0]["instrument_key"].strip()
        return keys, sorted(set(symbols) - set(keys))
    else:
        request = Request(
            "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz",
            headers={"Accept": "application/json"},
        )
        with urlopen(request, timeout=60) as response:
            payload = gzip.decompress(response.read())
        instruments = json.loads(payload)
    seed_symbols = {symbol.upper(): symbol.upper().removesuffix(".NS") for symbol in symbols if symbol != "^NSEI"}
    wanted = set(seed_symbols.values())
    candidates: dict[str, list[dict]] = {}
    for instrument in instruments:
        if instrument.get("segment") == "NSE_EQ" and instrument.get("instrument_type") == "EQ":
            symbol = str(instrument.get("trading_symbol", "")).upper()
            if symbol in wanted:
                candidates.setdefault(symbol, []).append(instrument)
    keys = {
        seed_symbol: candidates[trading_symbol][0]["instrument_key"]
        for seed_symbol, trading_symbol in seed_symbols.items()
        if len(candidates.get(trading_symbol, [])) == 1
    }
    index_candidates = [row for row in instruments if row.get("segment") == "NSE_INDEX"
                        and row.get("instrument_type") == "INDEX"
                        and str(row.get("name", "")).strip().casefold() == "nifty 50"]
    if "^NSEI" in symbols and len(index_candidates) == 1:
        keys["^NSEI"] = index_candidates[0]["instrument_key"]
    aliases = {}
    path = Path(overrides_path) if overrides_path else Path(__file__).resolve().parents[2] / "data" / "universes" / "upstox_symbol_overrides.csv"
    if path.exists():
        with path.open(newline="", encoding="utf-8") as file:
            for row in csv.DictReader(file):
                seed_symbol = row.get("seed_symbol", "").strip().upper()
                trading_symbol = row.get("trading_symbol", "").strip().upper()
                if seed_symbol and trading_symbol:
                    aliases[seed_symbol] = trading_symbol
    for seed_symbol, trading_symbol in aliases.items():
        matches = candidates.get(trading_symbol.removesuffix(".NS"), [])
        if len(matches) == 1 and seed_symbol in wanted:
            keys[seed_symbol] = matches[0]["instrument_key"]
    return keys, sorted(set(symbols) - set(keys))
