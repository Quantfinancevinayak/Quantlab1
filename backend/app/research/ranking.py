"""Cross-sectional, rebalance-date portfolio ranking for passing entry candidates."""

from collections.abc import Mapping
import math

import pandas as pd


TOP_STOCK_COUNT = 20
SCORE_WEIGHTS = {
    "rsi_zscore": 0.25,
    "historical_volatility": 0.25,
    "adx": 0.25,
    "rs_20": 0.125,
    "rs_55": 0.125,
}


def rank_candidates(
    candidate_factors: Mapping[str, Mapping[str, float | None]],
    top_n: int = TOP_STOCK_COUNT,
) -> list[dict]:
    """Rank passing candidates by weighted percentile scores; lower volatility is preferred."""
    if top_n < 1:
        raise ValueError("top_n must be positive")
    symbols = sorted(candidate_factors)
    if not symbols:
        return []

    values = pd.DataFrame.from_dict(candidate_factors, orient="index").reindex(columns=SCORE_WEIGHTS)
    values = values.apply(pd.to_numeric, errors="coerce").replace([math.inf, -math.inf], float("nan"))
    component_scores = pd.DataFrame(index=values.index)
    for factor in SCORE_WEIGHTS:
        series = values[factor]
        if series.notna().any():
            # Missing observations get a neutral, cross-sectional median score.
            series = series.fillna(series.median())
        else:
            component_scores[factor] = 0.5
            continue
        component_scores[factor] = series.rank(method="average", pct=True, ascending=True)
        if factor == "historical_volatility":
            component_scores[factor] = 1.0 - component_scores[factor] + (1.0 / len(series))
    component_scores = component_scores.clip(0.0, 1.0)
    weighted = sum(component_scores[factor] * weight for factor, weight in SCORE_WEIGHTS.items())

    rows = []
    for symbol in symbols:
        rows.append({
            "symbol": symbol,
            "score": float(weighted.loc[symbol]),
            "components": {factor: float(component_scores.loc[symbol, factor]) for factor in SCORE_WEIGHTS},
        })
    return sorted(rows, key=lambda row: (-row["score"], row["symbol"]))[:top_n]
