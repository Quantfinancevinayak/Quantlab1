import pytest

from app.research.monte_carlo import block_bootstrap_projection
from app.schemas.backtest import MonteCarloRequest


def test_monte_carlo_defaults_cover_more_paths_and_a_longer_horizon():
    settings = MonteCarloRequest()

    assert settings.simulations == 5000
    assert settings.horizon_days == 1260


def test_block_bootstrap_is_reproducible_and_reports_tail_risk():
    returns = [0.01, -0.02, 0.015, 0.0, -0.01, 0.025] * 20

    first = block_bootstrap_projection(
        returns, 100_000, simulations=200, horizon_days=40, block_length=5, seed=17,
    )
    second = block_bootstrap_projection(
        returns, 100_000, simulations=200, horizon_days=40, block_length=5, seed=17,
    )

    assert first == second
    assert len(first["fan"]) == 40
    assert first["fan"][-1]["p5"] <= first["fan"][-1]["p50"] <= first["fan"][-1]["p95"]
    assert 0 <= first["probability_of_loss"] <= 1
    assert first["maximum_drawdown_percentiles"]["p5"] <= 0


@pytest.mark.parametrize("returns", [[], [0.01], [0.01, float("nan")], [0.01, -1.1]])
def test_block_bootstrap_rejects_unusable_returns(returns):
    with pytest.raises(ValueError):
        block_bootstrap_projection(returns, 100_000, simulations=100, horizon_days=20, block_length=2)


def test_block_bootstrap_rejects_a_block_longer_than_history():
    with pytest.raises(ValueError, match="block_length"):
        block_bootstrap_projection([0.01, -0.01], 100_000, block_length=3)
