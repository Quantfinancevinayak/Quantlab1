"""Market-data provider boundary and the initial yfinance implementation."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

import pandas as pd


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

        frame = yf.Ticker(symbol).history(
            start=start.isoformat(),
            end=end_exclusive.isoformat(),
            interval="1d",
            auto_adjust=False,
            actions=True,
        )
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
