from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from fastapi import HTTPException

from app.core import get_settings
from app.api.v1.backtests import router as backtests_router
from app.api.v1.data import router as data_router
from app.api.v1.strategies import router as strategies_router
from app.api.v1.validation import router as validation_router
from app.research.indicators import IndicatorEngine
from app.db.session import engine

app = FastAPI(title="Quantlab Research Platform", version="0.3.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(strategies_router)
app.include_router(backtests_router)
app.include_router(data_router)
app.include_router(validation_router)


@app.get("/api/v1/indicators")
def indicators() -> list[dict]:
    return IndicatorEngine.definitions()


@app.get("/health")
@app.get("/ready")
def ready() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    return {"status": "ready", "database": "connected"}
