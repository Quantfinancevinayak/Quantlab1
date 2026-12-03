import pytest

from app.models import Security
from app.services.security_master import import_security_master, parse_security_csv


def test_security_master_import_is_idempotent_and_exchange_qualified(session):
    content = (
        "symbol,exchange,company_name,isin,instrument_type\n"
        "ABC,NSE,Alpha Ltd,INE000A01001,EQUITY\n"
        "ABC,BSE,Alpha Ltd,INE000A01002,EQUITY\n"
    )
    first = import_security_master(session, content, "fixture")
    second = import_security_master(session, content, "fixture")

    assert first.status == second.status == "succeeded"
    assert session.query(Security).count() == 2


def test_security_parser_rejects_duplicate_exchange_symbol():
    content = "symbol,exchange\nABC,NSE\nABC,NSE\n"
    with pytest.raises(ValueError, match="Duplicate security"):
        parse_security_csv(content)
