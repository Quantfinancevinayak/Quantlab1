"""Process-local state for the no-database development workflow."""

strategies: dict[int, dict] = {}
backtests: dict[int, dict] = {}
next_strategy_id = 1
next_backtest_id = 1
