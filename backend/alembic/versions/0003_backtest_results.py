"""Add backtest runs, daily portfolio output, positions, trades and metrics."""

from alembic import op
import sqlalchemy as sa

revision = "0003_backtest_results"
down_revision = "0002_strategies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "backtest_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("strategy_id", sa.Integer(), sa.ForeignKey("strategies.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("universe", sa.String(120), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("rebalance_frequency", sa.String(16), nullable=False),
        sa.Column("initial_capital", sa.Numeric(20, 4), nullable=False),
        sa.Column("execution_parameters", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error_message", sa.String(2000)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_backtest_runs_strategy_id", "backtest_runs", ["strategy_id"])
    op.create_index("ix_backtest_runs_status", "backtest_runs", ["status"])

    op.create_table(
        "backtest_metrics",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("backtest_run_id", sa.Integer(), sa.ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("cagr", sa.Numeric(20, 8)),
        sa.Column("sharpe", sa.Numeric(20, 8)),
        sa.Column("sortino", sa.Numeric(20, 8)),
        sa.Column("maximum_drawdown", sa.Numeric(20, 8)),
        sa.Column("calmar", sa.Numeric(20, 8)),
        sa.Column("volatility", sa.Numeric(20, 8)),
        sa.Column("win_rate", sa.Numeric(20, 8)),
        sa.Column("profit_factor", sa.Numeric(20, 8)),
        sa.Column("turnover", sa.Numeric(20, 8)),
        sa.Column("total_trades", sa.Integer(), nullable=False),
        sa.Column("total_return", sa.Numeric(20, 8)),
        sa.UniqueConstraint("backtest_run_id", name="uq_backtest_metrics_run"),
    )

    op.create_table(
        "daily_portfolio_returns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("backtest_run_id", sa.Integer(), sa.ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("portfolio_return", sa.Numeric(20, 10), nullable=False),
        sa.Column("benchmark_return", sa.Numeric(20, 10)),
        sa.Column("portfolio_value", sa.Numeric(24, 8), nullable=False),
        sa.Column("benchmark_value", sa.Numeric(24, 8)),
        sa.Column("drawdown", sa.Numeric(20, 10), nullable=False),
        sa.UniqueConstraint("backtest_run_id", "date", name="uq_daily_return_run_date"),
    )
    op.create_index("ix_daily_portfolio_returns_backtest_run_id", "daily_portfolio_returns", ["backtest_run_id"])
    op.create_index("ix_daily_returns_run_date", "daily_portfolio_returns", ["backtest_run_id", "date"])

    op.create_table(
        "portfolio_positions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("backtest_run_id", sa.Integer(), sa.ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False),
        sa.Column("entry_price", sa.Numeric(20, 8), nullable=False),
        sa.Column("market_value", sa.Numeric(24, 8), nullable=False),
        sa.Column("portfolio_weight", sa.Numeric(20, 10), nullable=False),
        sa.UniqueConstraint("backtest_run_id", "date", "security_id", name="uq_position_run_date_security"),
    )
    op.create_index("ix_portfolio_positions_backtest_run_id", "portfolio_positions", ["backtest_run_id"])
    op.create_index("ix_portfolio_positions_security_id", "portfolio_positions", ["security_id"])
    op.create_index("ix_positions_run_date", "portfolio_positions", ["backtest_run_id", "date"])

    op.create_table(
        "trades",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("backtest_run_id", sa.Integer(), sa.ForeignKey("backtest_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("quantity", sa.Numeric(24, 8), nullable=False),
        sa.Column("reference_price", sa.Numeric(20, 8), nullable=False),
        sa.Column("execution_price", sa.Numeric(20, 8), nullable=False),
        sa.Column("gross_notional", sa.Numeric(24, 8), nullable=False),
        sa.Column("total_costs", sa.Numeric(20, 8), nullable=False),
        sa.Column("realized_pnl", sa.Numeric(24, 8)),
        sa.Column("cost_breakdown", sa.JSON(), nullable=False),
    )
    op.create_index("ix_trades_backtest_run_id", "trades", ["backtest_run_id"])
    op.create_index("ix_trades_security_id", "trades", ["security_id"])
    op.create_index("ix_trades_run_date", "trades", ["backtest_run_id", "trade_date"])


def downgrade() -> None:
    op.drop_index("ix_trades_run_date", table_name="trades")
    op.drop_index("ix_trades_security_id", table_name="trades")
    op.drop_index("ix_trades_backtest_run_id", table_name="trades")
    op.drop_table("trades")
    op.drop_index("ix_positions_run_date", table_name="portfolio_positions")
    op.drop_index("ix_portfolio_positions_security_id", table_name="portfolio_positions")
    op.drop_index("ix_portfolio_positions_backtest_run_id", table_name="portfolio_positions")
    op.drop_table("portfolio_positions")
    op.drop_index("ix_daily_returns_run_date", table_name="daily_portfolio_returns")
    op.drop_index("ix_daily_portfolio_returns_backtest_run_id", table_name="daily_portfolio_returns")
    op.drop_table("daily_portfolio_returns")
    op.drop_table("backtest_metrics")
    op.drop_index("ix_backtest_runs_status", table_name="backtest_runs")
    op.drop_index("ix_backtest_runs_strategy_id", table_name="backtest_runs")
    op.drop_table("backtest_runs")
