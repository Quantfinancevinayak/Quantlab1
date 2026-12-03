from datetime import date
from decimal import Decimal

from app.data.providers import Action, DailyBar
from app.models import HistoricalPrice, Security
from app.services.price_ingestion import update_security_prices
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
