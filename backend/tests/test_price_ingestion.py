from datetime import date, timedelta
from decimal import Decimal

from app.data.providers import Action, DailyBar
from app.models import DailyIndicatorSnapshot, HistoricalPrice, Security
from app.services.price_ingestion import clean_daily_data, update_security_prices
from app.repositories.prices import PriceRepository
from app.services.indicator_snapshots import rebuild_indicator_snapshots
import pytest


class FakeProvider:
    name = "fixture"

    def __init__(self):
        self.calls = []

    def fetch_daily(self, symbol, start, end_exclusive):
        self.calls.append((symbol, start, end_exclusive))
        return (
            [DailyBar(date(2020, 1, 2), Decimal("10"), Decimal("12"), Decimal("9"), Decimal("11"), Decimal("10.5"), 100)],
            [Action(date(2020, 1, 2), "DIVIDEND", Decimal("0.5"))],
        )


class FailedProvider:
    name = "fixture"

    def fetch_daily(self, symbol, start, end_exclusive):
        raise RuntimeError("provider unavailable")


def test_price_ingestion_is_idempotent_and_persists_actions(session):
    security = Security(symbol="AAA.NS", exchange="NSE", instrument_type="EQUITY")
    session.add(security)
    session.commit()
    provider = FakeProvider()

    first = update_security_prices(session, security, provider, date(2010, 1, 1), date(2020, 1, 2))
    second = update_security_prices(session, security, provider, date(2010, 1, 1), date(2020, 1, 3))

    assert first.status == second.status == "succeeded"
    assert session.query(HistoricalPrice).count() == 1
    assert provider.calls[1][1] == date(2020, 1, 2)  # Re-fetch latest date for corrections.


def test_failed_provider_call_is_audited(session):
    security = Security(symbol="AAA.NS", exchange="NSE", instrument_type="EQUITY")
    session.add(security)
    session.commit()

    with pytest.raises(RuntimeError, match="provider unavailable"):
        update_security_prices(session, security, FailedProvider(), date(2020, 1, 1), date(2020, 1, 2))

    from app.models import DataImport

    failed = session.query(DataImport).one()
    assert failed.status == "failed"
    assert "provider unavailable" in failed.details["error"]


def test_cleaner_drops_invalid_and_out_of_range_bars():
    bars = [
        DailyBar(date(2020, 1, 2), Decimal("10"), Decimal("12"), Decimal("9"), Decimal("11"), Decimal("10"), 100),
        DailyBar(date(2020, 1, 3), Decimal("10"), Decimal("8"), Decimal("9"), Decimal("11"), Decimal("10"), 100),
        DailyBar(date(2020, 2, 1), Decimal("10"), Decimal("12"), Decimal("9"), Decimal("11"), Decimal("10"), 100),
    ]
    clean, _ = clean_daily_data(bars, [], date(2020, 1, 1), date(2020, 2, 1))
    assert [bar.date for bar in clean] == [date(2020, 1, 2)]


def test_price_repository_filters_security_ids_and_inclusive_date_range(session):
    first = Security(symbol="AAA.NS", exchange="NSE", instrument_type="EQUITY")
    second = Security(symbol="BBB.NS", exchange="NSE", instrument_type="EQUITY")
    session.add_all([first, second])
    session.flush()
    for security, day in [(first, date(2020, 1, 1)), (first, date(2020, 1, 2)),
                          (first, date(2020, 1, 3)), (second, date(2020, 1, 2))]:
        session.add(HistoricalPrice(security_id=security.id, date=day, close=Decimal("10"), source="test"))
    session.commit()

    rows = list(PriceRepository(session, batch_size=1).iter_prices(
        [first.id], date(2020, 1, 2), date(2020, 1, 2)))
    assert [(row.security_id, row.date) for row in rows] == [(first.id, date(2020, 1, 2))]


def test_indicator_snapshots_are_upserted_in_parameter_safe_batches(session, monkeypatch):
    security = Security(symbol="BATCH.NS", exchange="NSE", instrument_type="EQUITY")
    session.add(security)
    session.flush()
    start = date(2020, 1, 1)
    session.add_all([
        HistoricalPrice(
            security_id=security.id, date=start + timedelta(days=index),
            open=Decimal("100"), high=Decimal("102"), low=Decimal("98"),
            close=Decimal(str(100 + index / 100)), adjusted_close=Decimal("100"),
            volume=1000, source="fixture",
        ) for index in range(501)
    ])
    session.commit()
    original_execute = session.execute
    batch_sizes = []

    def track_execute(statement, *args, **kwargs):
        if getattr(getattr(statement, "table", None), "name", None) == "daily_indicator_snapshots":
            batch_sizes.append(len(statement._multi_values[0]))
        return original_execute(statement, *args, **kwargs)

    monkeypatch.setattr(session, "execute", track_execute)
    written = rebuild_indicator_snapshots(session, [security.id])

    assert written == 501
    assert batch_sizes == [500, 1]
    assert session.query(DailyIndicatorSnapshot).count() == 501
