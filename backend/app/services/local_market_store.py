"""Persistent JSON cache for the local Yahoo daily-price universe."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import tempfile

from app.data.providers import DailyBar


def _safe_symbol(symbol: str) -> str:
    return re.sub(r"[^A-Z0-9._^=&-]", "_", symbol.upper())


class LocalMarketStore:
    def __init__(self, root: Path):
        self.root = root

    def path_for(self, symbol: str) -> Path:
        return self.root / f"{_safe_symbol(symbol)}.json"

    def read(self, symbol: str) -> list[DailyBar]:
        path = self.path_for(symbol)
        if not path.exists():
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("symbol") != symbol.upper() or payload.get("interval") != "1d":
                raise ValueError("symbol or interval metadata does not match")
            bars = [DailyBar(
                date=date.fromisoformat(item["date"]),
                open=Decimal(item["open"]) if item.get("open") is not None else None,
                high=Decimal(item["high"]) if item.get("high") is not None else None,
                low=Decimal(item["low"]) if item.get("low") is not None else None,
                close=Decimal(item["close"]) if item.get("close") is not None else None,
                adjusted_close=Decimal(item["adjusted_close"]) if item.get("adjusted_close") is not None else None,
                volume=int(item["volume"]) if item.get("volume") is not None else None,
            ) for item in payload["bars"]]
            if [bar.date for bar in bars] != sorted({bar.date for bar in bars}):
                raise ValueError("dates must be unique and sorted")
            return bars
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid local price JSON for {symbol} at {path}: {exc}") from exc

    def write(self, symbol: str, bars: list[DailyBar], updated_at: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path_for(symbol)
        payload = {
            "symbol": symbol.upper(), "interval": "1d", "updated_at": updated_at,
            "bars": [{
                "date": bar.date.isoformat(),
                "open": str(bar.open) if bar.open is not None else None,
                "high": str(bar.high) if bar.high is not None else None,
                "low": str(bar.low) if bar.low is not None else None,
                "close": str(bar.close) if bar.close is not None else None,
                "adjusted_close": str(bar.adjusted_close) if bar.adjusted_close is not None else None,
                "volume": bar.volume,
            } for bar in bars],
        }
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, separators=(",", ":"), allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def merge_bars(existing: list[DailyBar], downloaded: list[DailyBar]) -> tuple[list[DailyBar], list[DailyBar]]:
    """Return sorted deduplicated history and rows changed by the latest download."""
    previous = {bar.date: bar for bar in existing}
    merged = dict(previous)
    changed = []
    for bar in downloaded:
        if previous.get(bar.date) != bar:
            changed.append(bar)
        merged[bar.date] = bar
    return [merged[day] for day in sorted(merged)], changed
