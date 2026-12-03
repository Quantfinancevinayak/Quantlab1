from datetime import date

import pytest

from app.services.constituent_import import (
    constituents_on_date,
    import_constituents_csv,
    parse_constituent_csv,
)


def test_csv_import_preserves_point_in_time_membership(session):
    content = (
        "symbol,index_name,valid_from,valid_to,source,company_name\n"
        "AAA.NS,Nifty Test,2010-01-01,2015-12-31,fixture,Alpha Ltd\n"
        "AAA.NS,Nifty Test,2018-01-01,,fixture,Alpha Ltd\n"
        "BBB.NS,Nifty Test,2010-01-01,,fixture,Beta Ltd\n"
    )
    imported = import_constituents_csv(session, content, "fixture.csv")

    assert imported.status == "succeeded"
    assert imported.records_written == 3
    assert constituents_on_date(session, "Nifty Test", date(2014, 6, 1)) == ["AAA.NS", "BBB.NS"]
    assert constituents_on_date(session, "Nifty Test", date(2017, 6, 1)) == ["BBB.NS"]
    assert constituents_on_date(session, "Nifty Test", date(2020, 6, 1)) == ["AAA.NS", "BBB.NS"]


def test_parser_rejects_overlapping_intervals():
    content = (
        "symbol,index_name,valid_from,valid_to,source\n"
        "AAA.NS,Nifty Test,2010-01-01,2015-12-31,fixture\n"
        "AAA.NS,Nifty Test,2015-12-31,,fixture\n"
    )
    with pytest.raises(ValueError, match="Overlapping"):
        parse_constituent_csv(content)


def test_parser_rejects_invalid_dates():
    content = "symbol,index_name,valid_from,source\nAAA.NS,Nifty Test,not-a-date,fixture\n"
    with pytest.raises(ValueError, match="Invalid row 2"):
        parse_constituent_csv(content)
