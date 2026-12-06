from datetime import date

from pydantic import BaseModel, Field


class PriceDownloadRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=1000)
    start_date: date = date(2010, 1, 1)
    end_date: date | None = None


class UniverseDownloadRequest(BaseModel):
    start_date: date
    end_date: date
    benchmark_symbol: str | None = "^NSEI"


class ImportJobResponse(BaseModel):
    import_id: int
    status: str
    symbol_count: int


class ImportResponse(BaseModel):
    import_id: int
    status: str
    records_seen: int
    records_written: int
    details: dict
