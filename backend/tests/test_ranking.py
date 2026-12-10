from app.research.ranking import SCORE_WEIGHTS, TOP_STOCK_COUNT, rank_candidates


def test_weighted_ranking_prefers_lower_volatility_and_truncates_to_top_n():
    factors = {
        "LOW_VOL": {"rsi_zscore": 0, "historical_volatility": 0.1, "adx": 20, "rs_20": 0.01, "rs_55": 0.02},
        "HIGH_VOL": {"rsi_zscore": 0, "historical_volatility": 0.8, "adx": 20, "rs_20": 0.01, "rs_55": 0.02},
        "MOMENTUM": {"rsi_zscore": 2, "historical_volatility": 0.2, "adx": 50, "rs_20": 0.3, "rs_55": 0.4},
    }

    ranked = rank_candidates(factors, top_n=2)

    assert [row["symbol"] for row in ranked] == ["MOMENTUM", "LOW_VOL"]
    assert ranked[0]["score"] > ranked[1]["score"] > 0
    assert set(ranked[0]["components"]) == set(SCORE_WEIGHTS)


def test_ranking_has_neutral_relative_strength_when_factor_data_is_missing():
    ranked = rank_candidates({
        "A": {"rsi_zscore": 1, "historical_volatility": 0.2, "adx": 30},
        "B": {"rsi_zscore": -1, "historical_volatility": 0.4, "adx": 20},
    })

    assert len(ranked) == 2
    assert ranked[0]["symbol"] == "A"
    assert ranked[0]["components"]["rs_20"] == 0.5
    assert ranked[0]["components"]["rs_55"] == 0.5
    assert TOP_STOCK_COUNT == 20


def test_ranking_ties_are_deterministic_by_symbol():
    factors = {symbol: {key: 1 for key in SCORE_WEIGHTS} for symbol in ("B", "A")}

    assert [row["symbol"] for row in rank_candidates(factors)] == ["A", "B"]
