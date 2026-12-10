from datetime import date
from decimal import Decimal

from app.commands.refresh_local_market_data import _valid_bars
from app.data.providers import DailyBar


def _bar(day: int, close: str) -> DailyBar:
    value = Decimal(close)
    return DailyBar(date(2020, 1, day), value, value, value, value, value, 100)


def test_nifty_refresh_rejects_isolated_index_price_spikes():
    bars = [_bar(1, "10000"), _bar(2, "50"), _bar(3, "10050")]

    cleaned, rejected = _valid_bars(bars, "^NSEI")

    assert [bar.date for bar in cleaned] == [date(2020, 1, 1), date(2020, 1, 3)]
    assert rejected == 1


def test_nifty_refresh_keeps_valid_moves_within_daily_limit():
    bars = [_bar(1, "10000"), _bar(2, "12000"), _bar(3, "11000")]

    cleaned, rejected = _valid_bars(bars, "^NSEI")

    assert cleaned == bars
    assert rejected == 0
