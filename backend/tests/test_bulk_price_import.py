from datetime import date
from decimal import Decimal
from sqlalchemy.orm import sessionmaker

from app.data.providers import DailyBar
from app.models import DataImport, HistoricalPrice
from app.ingestion_worker import execute_import


class FixtureProvider:
    name = "fixture"

    def fetch_daily(self, symbol, start, end_exclusive):
        return ([DailyBar(date(2020, 1, 2), Decimal("10"), Decimal("12"), Decimal("9"),
                          Decimal("11"), Decimal("10.5"), 100)], [])


def test_ingestion_worker_persists_prices_and_completes_job(session, monkeypatch):
    job = DataImport(import_type="price_download_batch", source="fixture", status="queued", details={
        "symbols": ["AAA.NS"], "symbol_count": 1, "start_date": "2020-01-01",
        "end_date": "2020-01-03", "processed_symbols": [], "succeeded_symbols": [],
        "failed_symbols": [], "records_seen": 0, "records_written": 0, "progress": 0,
    })
    session.add(job)
    session.commit()
    factory = sessionmaker(bind=session.get_bind(), expire_on_commit=False)
    monkeypatch.setattr("app.ingestion_worker.SessionLocal", factory)

    execute_import(job.id, FixtureProvider())
    session.expire_all()
    saved = session.get(DataImport, job.id)

    assert saved.status == "succeeded"
    assert saved.details["processed_symbols"] == ["AAA.NS"]
    assert saved.details["progress"] == 100
    assert session.query(HistoricalPrice).count() == 1
