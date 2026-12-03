from fastapi import FastAPI
from fastapi import HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.data import router as data_router
from app.api.v1.backtests import router as backtests_router
from app.api.v1.strategies import router as strategies_router
from app.api.v1.validation import router as validation_router
from app.db.session import engine
from app.schemas.strategy import UniverseSelection
from app.services.universe_service import resolve_universe
from app.core import get_settings

app = FastAPI(title="Quantlab Research Platform", version="0.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
app.include_router(data_router)
app.include_router(strategies_router)
app.include_router(backtests_router)
app.include_router(validation_router)


@app.get("/api/v1/indicators")
def indicators() -> list[dict]:
    from app.research.indicators import IndicatorEngine

    return IndicatorEngine.definitions()


@app.get("/api/v1/universes")
def universes() -> list[dict]:
    seed = resolve_universe(UniverseSelection())
    return [{
        "name": seed.name,
        "version": seed.version,
        "symbol_count": len(seed.symbols),
        "mode": seed.mode,
        "completeness": seed.completeness,
        "survivorship_biased": seed.survivorship_biased,
    }]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict[str, str]:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Database is unavailable") from exc
    return {"status": "ready"}
