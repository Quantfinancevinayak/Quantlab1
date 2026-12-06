from datetime import date
from decimal import Decimal
from sqlalchemy.orm import sessionmaker

from app.api.v1.data import download_universe, get_import_job
from app.data.providers import DailyBar
from app.models import DataImport, HistoricalPrice
from app.schemas.data import UniverseDownloadRequest
from app.ingestion_worker import execute_import


class FixtureProvider:
    name = "fixture"

    def fetch_daily(self, symbol, start, end_exclusive):
        return ([DailyBar(date(2020, 1, 2), Decimal("10"), Decimal("12"), Decimal("9"),
                          Decimal("11"), Decimal("10.5"), 100)], [])


def test_universe_import_is_queued_and_reports_progress(session):
    result = download_universe(UniverseDownloadRequest(
        start_date=date(2020, 1, 1), end_date=date(2020, 12, 31),
    ), session)
    status = get_import_job(result.import_id, session)

    assert result.status == "queued"
    assert result.symbol_count == 499  # 498 seed symbols plus ^NSEI.
    assert status["progress"] == 0
    assert status["status"] == "queued"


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
