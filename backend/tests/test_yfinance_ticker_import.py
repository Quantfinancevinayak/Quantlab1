from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import select

from app.commands import load_market_data as importer
from app.data.providers import DailyBar, YFinanceDownloadProvider
from app.models import CorporateAction, DailyIndicatorSnapshot, HistoricalPrice, Security


def test_ticker_file_parser_deduplicates_and_ignores_comments(tmp_path: Path):
    ticker_file = tmp_path / "ticker.txt"
    ticker_file.write_text("infy.ns, TCS.NS # core\n\n^NSEI\nINFY.NS\n", encoding="utf-8")

    assert importer.read_tickers(ticker_file) == ["INFY.NS", "TCS.NS", "^NSEI"]


def test_empty_ticker_file_fails_before_data_replacement(tmp_path: Path):
    ticker_file = tmp_path / "ticker.txt"
    ticker_file.write_text("# add one Yahoo ticker per line\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="is empty"):
        importer.read_tickers(ticker_file)


def test_yfinance_download_provider_uses_max_daily_and_stores_only_ohlcv(monkeypatch):
    frame = pd.DataFrame(
        [[10, 12, 9, 11, 10.5, 100], [11, 13, 10, 12, 11.5, 150]],
        columns=pd.MultiIndex.from_product(
            [["Open", "High", "Low", "Close", "Adj Close", "Volume"], ["ABC.NS"]]
        ),
        index=pd.to_datetime(["2024-01-02", "2024-01-03"]),
    )
    calls = []
    monkeypatch.setitem(__import__("sys").modules, "yfinance", SimpleNamespace(
        download=lambda ticker, **kwargs: calls.append((ticker, kwargs)) or frame
    ))

    bars = YFinanceDownloadProvider().fetch_max_daily("ABC.NS")

    assert calls == [("ABC.NS", {
        "period": "max", "interval": "1d", "auto_adjust": False,
        "progress": False, "threads": False, "timeout": 30,
    })]
    assert [bar.date for bar in bars] == [date(2024, 1, 2), date(2024, 1, 3)]
    assert bars[0].open == Decimal("10")
    assert bars[0].high == Decimal("12")
    assert bars[0].low == Decimal("9")
    assert bars[0].close == Decimal("11")
    assert bars[0].volume == 100
    assert bars[0].adjusted_close == Decimal("10.5")


def test_yfinance_provider_fetches_only_the_requested_incremental_window(monkeypatch):
    frame = pd.DataFrame(
        [[10, 12, 9, 11, 10.5, 100]],
        columns=pd.MultiIndex.from_product(
            [["Open", "High", "Low", "Close", "Adj Close", "Volume"], ["ABC.NS"]]
        ),
        index=pd.to_datetime(["2024-01-03"]),
    )
    calls = []
    monkeypatch.setitem(__import__("sys").modules, "yfinance", SimpleNamespace(
        download=lambda ticker, **kwargs: calls.append((ticker, kwargs)) or frame
    ))

    bars = YFinanceDownloadProvider().fetch_daily(
        "ABC.NS", date(2024, 1, 2), date(2024, 1, 5)
    )

    assert calls == [("ABC.NS", {
        "start": "2024-01-02", "end": "2024-01-05", "interval": "1d",
        "auto_adjust": False, "progress": False, "threads": False, "timeout": 30,
    })]
    assert [bar.date for bar in bars] == [date(2024, 1, 3)]


def test_replace_market_data_replaces_prices_and_only_persists_raw_ohlcv(session, monkeypatch):
    old = Security(symbol="OLD.NS", exchange="NSE", instrument_type="EQUITY")
    session.add(old)
    session.flush()
    session.add(HistoricalPrice(
        security_id=old.id, date=date(2020, 1, 2), open=1, high=1, low=1, close=1,
        adjusted_close=1, volume=1, source="old",
    ))
    session.add(CorporateAction(
        security_id=old.id, date=date(2020, 1, 2), action_type="DIVIDEND", amount=1, source="old",
    ))
    session.commit()
    monkeypatch.setattr(importer, "SessionLocal", lambda: session)
    rows = [DailyBar(date(2024, 1, 2), Decimal("10"), Decimal("12"), Decimal("9"),
                     Decimal("11"), None, 100)]

    count = importer.replace_market_data(["ABC.NS"], {"ABC.NS": rows}, {})

    stored = session.scalars(select(HistoricalPrice)).all()
    security = session.scalar(select(Security).where(Security.symbol == "ABC.NS"))
    assert count == 1
    assert len(stored) == 1
    assert stored[0].security_id == security.id
    assert stored[0].source == "yfinance"
    assert stored[0].adjusted_close is None
    assert session.scalar(select(CorporateAction.id)) is None
    assert session.scalar(select(DailyIndicatorSnapshot.id)) is not None
