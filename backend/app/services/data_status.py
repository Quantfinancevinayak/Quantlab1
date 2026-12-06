from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import DailyIndicatorSnapshot, DataImport, HistoricalPrice, IndexConstituent, Security


def get_data_status(session: Session) -> dict:
    return {
        "security_count": session.scalar(select(func.count()).select_from(Security)) or 0,
        "price_row_count": session.scalar(select(func.count()).select_from(HistoricalPrice)) or 0,
        "indicator_snapshot_count": session.scalar(select(func.count()).select_from(DailyIndicatorSnapshot)) or 0,
        "price_coverage": [
            {"symbol": symbol, "first_date": first.isoformat(), "last_date": last.isoformat(), "rows": count}
            for symbol, first, last, count in session.execute(
                select(
                    Security.symbol,
                    func.min(HistoricalPrice.date),
                    func.max(HistoricalPrice.date),
                    func.count(HistoricalPrice.id),
                )
                .join(HistoricalPrice, HistoricalPrice.security_id == Security.id)
                .group_by(Security.id, Security.symbol)
                .order_by(Security.symbol)
            )
        ],
        "constituent_membership_count": session.scalar(select(func.count()).select_from(IndexConstituent)) or 0,
        "membership_coverage": [
            {
                "index_name": index_name,
                "earliest_valid_from": first.isoformat(),
                "latest_valid_to": last.isoformat() if last else None,
                "membership_rows": count,
            }
            for index_name, first, last, count in session.execute(
                select(
                    IndexConstituent.index_name,
                    func.min(IndexConstituent.valid_from),
                    func.max(IndexConstituent.valid_to),
                    func.count(IndexConstituent.id),
                )
                .group_by(IndexConstituent.index_name)
                .order_by(IndexConstituent.index_name)
            )
        ],
        "recent_imports": [
            {
                "id": item.id,
                "type": item.import_type,
                "source": item.source,
                "status": item.status,
                "records_seen": item.records_seen,
                "records_written": item.records_written,
                "started_at": item.started_at.isoformat() if item.started_at else None,
            }
            for item in session.scalars(select(DataImport).order_by(DataImport.id.desc()).limit(20))
        ],
    }
