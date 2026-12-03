from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Security


def get_or_create_security(
    session: Session,
    symbol: str,
    company_name: str | None = None,
    exchange: str | None = None,
    isin: str | None = None,
) -> Security:
    normalized = symbol.strip().upper()
    market = exchange or "NSE"
    security = session.scalar(
        select(Security).where(Security.symbol == normalized, Security.exchange == market)
    )
    if security is None:
        security = Security(
            symbol=normalized,
            company_name=company_name.strip() if company_name else None,
            exchange=market,
            isin=isin.strip().upper() if isin else None,
        )
        session.add(security)
        session.flush()
    else:
        if company_name:
            security.company_name = company_name.strip()
        if exchange:
            security.exchange = exchange
        if isin:
            security.isin = isin.strip().upper()
    return security
