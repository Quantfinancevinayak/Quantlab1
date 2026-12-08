"""Centralized, date- and security-filtered historical price queries."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import HistoricalPrice


class PriceRepository:
    def __init__(self, session: Session, batch_size: int = 10_000):
        self.session = session
        self.batch_size = batch_size

    def query(self, security_ids: list[int], start_date: date, end_date: date):
        if not security_ids:
            return select(
                HistoricalPrice.security_id, HistoricalPrice.date, HistoricalPrice.open,
                HistoricalPrice.high, HistoricalPrice.low, HistoricalPrice.close,
                HistoricalPrice.adjusted_close, HistoricalPrice.volume,
            ).where(False)
        return (select(
                    HistoricalPrice.security_id, HistoricalPrice.date, HistoricalPrice.open,
                    HistoricalPrice.high, HistoricalPrice.low, HistoricalPrice.close,
                    HistoricalPrice.adjusted_close, HistoricalPrice.volume,
                )
                .where(HistoricalPrice.security_id.in_(security_ids),
                       HistoricalPrice.date >= start_date, HistoricalPrice.date <= end_date)
                .order_by(HistoricalPrice.security_id, HistoricalPrice.date))

    def iter_prices(self, security_ids: list[int], start_date: date,
                    end_date: date):
        result = self.session.execute(self.query(security_ids, start_date, end_date)).yield_per(self.batch_size)
        try:
            yield from result
        finally:
            result.close()
