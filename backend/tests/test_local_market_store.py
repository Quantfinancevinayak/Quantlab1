from datetime import date, timedelta
from decimal import Decimal
import math
import numpy as np
import pandas as pd
from sqlalchemy import select

from app.data.providers import DailyBar
from app.commands.refresh_local_market_data import _sync_symbol
from app.models import DailyIndicatorSnapshot, HistoricalPrice, Security
from app.services.indicator_snapshots import (
    rebuild_indicator_snapshots,
    rebuild_relative_strength_snapshots,
)
from app.services.local_market_store import LocalMarketStore, merge_bars


def bar(day: int, close: str) -> DailyBar:
    value = Decimal(close)
    return DailyBar(date(2024, 1, day), value, value + 1, value - 1,
                    value, None, 100)


def test_json_store_round_trips_decimal_history_atomically(tmp_path):
    store = LocalMarketStore(tmp_path)
    expected = [bar(2, "10.12345678"), bar(3, "11")]

    store.write("ABC.NS", expected, "2024-01-04T00:00:00+00:00")

    actual = store.read("ABC.NS")
    assert actual == expected
    assert not list(tmp_path.glob("*.tmp"))


def test_merge_keeps_old_dates_and_replaces_duplicate_date_with_latest_bar():
    old = [bar(2, "10"), bar(3, "11")]
    corrected = bar(3, "12")
    added = bar(4, "13")

    merged, changed = merge_bars(old, [corrected, added])

    assert merged == [old[0], corrected, added]
    assert changed == [corrected, added]


def test_database_recovery_deduplicates_changed_rows_also_missing_from_postgres(session):
    bars = [bar(2, "10"), bar(3, "11")]

    written, snapshot_id, changed_from = _sync_symbol(
        session, "ABC.NS", bars, bars, expected_existing_count=1,
    )

    assert written == 2
    assert snapshot_id is not None
    assert changed_from is None
    assert session.query(HistoricalPrice).count() == 2


def test_incremental_indicator_rebuild_matches_full_history_at_the_latest_date(session):
    security = Security(symbol="LONG.NS", exchange="NSE", instrument_type="EQUITY")
    session.add(security)
    session.flush()
    first_day = date(2022, 1, 1)
    closes = [100 + index * 0.05 + math.sin(index / 7) for index in range(620)]
    prices = []
    for index, close in enumerate(closes):
        day = first_day + timedelta(days=index)
        prices.append(HistoricalPrice(
            security_id=security.id, date=day, open=close - 0.1,
            high=close + 2, low=close - 2, close=close,
            adjusted_close=close, volume=1000 + index, source="test",
        ))
    session.add_all(prices)
    session.commit()
    rebuild_indicator_snapshots(session, [security.id])

    changed_index = 610
    changed_day = first_day + timedelta(days=changed_index)
    changed_price = session.scalar(select(HistoricalPrice).where(
        HistoricalPrice.security_id == security.id,
        HistoricalPrice.date == changed_day,
    ))
    changed_price.close = Decimal("150")
    changed_price.adjusted_close = Decimal("150")
    changed_price.high = Decimal("152")
    session.commit()

    rebuild_indicator_snapshots(session, [security.id], changed_from=changed_day)
    incremental = session.scalar(select(DailyIndicatorSnapshot).where(
        DailyIndicatorSnapshot.security_id == security.id,
        DailyIndicatorSnapshot.date == first_day + timedelta(days=619),
    ))
    observed = (float(incremental.ema), float(incremental.rsi), float(incremental.obv),
                float(incremental.accumulation_distribution))

    rebuild_indicator_snapshots(session, [security.id])
    full = session.scalar(select(DailyIndicatorSnapshot).where(
        DailyIndicatorSnapshot.security_id == security.id,
        DailyIndicatorSnapshot.date == first_day + timedelta(days=619),
    ))
    expected = (float(full.ema), float(full.rsi), float(full.obv),
                float(full.accumulation_distribution))

    assert np.allclose(observed, expected, rtol=1e-5, atol=1e-5)


def test_incremental_relative_strength_rebuild_matches_full_history(session):
    benchmark = Security(symbol="^NSEI", exchange="NSE", instrument_type="INDEX")
    security = Security(symbol="REL.NS", exchange="NSE", instrument_type="EQUITY")
    session.add_all([benchmark, security])
    session.flush()
    first_day = date(2022, 1, 1)
    benchmark_rows, stock_rows = [], []
    for index in range(620):
        day = first_day + timedelta(days=index)
        benchmark_close = 1000 + index * 0.4 + math.sin(index / 8)
        stock_close = 100 + index * 0.08 + math.cos(index / 9)
        benchmark_rows.append(HistoricalPrice(
            security_id=benchmark.id, date=day, open=benchmark_close - 1,
            high=benchmark_close + 2, low=benchmark_close - 2,
            close=benchmark_close, adjusted_close=benchmark_close,
            volume=1000, source="test",
        ))
        stock_rows.append(HistoricalPrice(
            security_id=security.id, date=day, open=stock_close - 1,
            high=stock_close + 2, low=stock_close - 2,
            close=stock_close, adjusted_close=stock_close,
            volume=1000, source="test",
        ))
    session.add_all([*benchmark_rows, *stock_rows])
    session.commit()
    rebuild_indicator_snapshots(session, [benchmark.id, security.id])

    changed_index = 610
    changed_day = first_day + timedelta(days=changed_index)
    benchmark_price = session.scalar(select(HistoricalPrice).where(
        HistoricalPrice.security_id == benchmark.id,
        HistoricalPrice.date == changed_day,
    ))
    benchmark_price.close = Decimal("1400")
    benchmark_price.adjusted_close = Decimal("1400")
    benchmark_price.high = Decimal("1402")
    session.commit()
    rebuild_relative_strength_snapshots(session, changed_from=changed_day)
    latest_day = first_day + timedelta(days=619)
    incremental = session.scalar(select(DailyIndicatorSnapshot).where(
        DailyIndicatorSnapshot.security_id == security.id,
        DailyIndicatorSnapshot.date == latest_day,
    ))
    observed = (float(incremental.relative_strength), float(incremental.rs_20), float(incremental.rs_55))

    rebuild_relative_strength_snapshots(session)
    full = session.scalar(select(DailyIndicatorSnapshot).where(
        DailyIndicatorSnapshot.security_id == security.id,
        DailyIndicatorSnapshot.date == latest_day,
    ))
    expected = (float(full.relative_strength), float(full.rs_20), float(full.rs_55))

    assert np.allclose(observed, expected, rtol=1e-8, atol=1e-8)
