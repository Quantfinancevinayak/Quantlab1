"""Persist fixed-default daily indicator snapshots."""

from alembic import op
import sqlalchemy as sa


revision = "0005_daily_indicator_snapshots"
down_revision = "0004_validation_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "daily_indicator_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(20, 8)),
        sa.Column("high", sa.Numeric(20, 8)),
        sa.Column("low", sa.Numeric(20, 8)),
        sa.Column("close", sa.Numeric(20, 8)),
        sa.Column("adjusted_close", sa.Numeric(20, 8)),
        sa.Column("volume", sa.Numeric(24, 4)),
        sa.Column("daily_return", sa.Numeric(20, 12)),
        *[sa.Column(name, sa.Numeric(28, 12)) for name in (
            "sma", "ema", "wma", "rsi", "macd", "atr", "keltner", "supertrend",
            "ichimoku", "bollinger", "roc", "volume_sma", "momentum", "stochastic_rsi",
            "vwap", "mfi", "cmf", "accumulation_distribution", "obv", "cci", "williams_r",
            "stochastic", "historical_volatility", "parkinson_volatility", "relative_strength", "adx",
        )],
        sa.Column("calculation_version", sa.String(32), nullable=False, server_default="default-v1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("security_id", "date", name="uq_indicator_snapshot_security_date"),
    )
    op.create_index("ix_daily_indicator_snapshots_security_id", "daily_indicator_snapshots", ["security_id"])
    op.create_index("ix_indicator_snapshots_date_security", "daily_indicator_snapshots", ["date", "security_id"])


def downgrade() -> None:
    op.drop_index("ix_indicator_snapshots_date_security", table_name="daily_indicator_snapshots")
    op.drop_index("ix_daily_indicator_snapshots_security_id", table_name="daily_indicator_snapshots")
    op.drop_table("daily_indicator_snapshots")
