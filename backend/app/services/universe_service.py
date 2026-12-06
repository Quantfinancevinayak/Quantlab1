"""Resolve the supplied current-only seed universe and explicitly label its limits."""

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from app.schemas.strategy import UniverseSelection

SEED_PATH = Path(__file__).resolve().parents[2] / "data" / "universes" / "nifty500_user_seed.csv"
SEED_NAME = "NIFTY500_USER_SEED"


def seed_symbols() -> list[str]:
    symbols = pd.read_csv(SEED_PATH, usecols=["symbol"])["symbol"].astype(str).str.upper().tolist()
    if len(symbols) != len(set(symbols)):
        raise RuntimeError("Seed universe contains duplicate symbols")
    return symbols


@dataclass(frozen=True)
class ResolvedUniverse:
    name: str
    version: str
    symbols: list[str]
    mode: str
    completeness: str
    survivorship_biased: bool


def resolve_universe(selection: UniverseSelection) -> ResolvedUniverse:
    if selection.mode == "point_in_time":
        raise ValueError("Point-in-time universe resolution requires a formation date and database session")
    if selection.mode == "custom":
        symbols = sorted({symbol.strip().upper() for symbol in selection.symbols if symbol.strip()})
        if not symbols:
            raise ValueError("Custom universe contains no valid symbols")
        return ResolvedUniverse(selection.name, selection.version, symbols, "custom", "user_defined", selection.survivorship_biased)
    if selection.name != SEED_NAME:
        raise ValueError(f"Unknown current-constituent seed universe: {selection.name}")
    symbols = seed_symbols()
    return ResolvedUniverse(SEED_NAME, selection.version, symbols, "current_constituents", "incomplete_user_seed", True)
