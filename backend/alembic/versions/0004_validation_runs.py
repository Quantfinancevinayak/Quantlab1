"""Persist robustness and walk-forward validation outputs."""

from alembic import op
import sqlalchemy as sa

revision = "0004_validation_runs"
down_revision = "0003_backtest_results"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "validation_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("backtest_run_id", sa.Integer(), sa.ForeignKey("backtest_runs.id", ondelete="CASCADE")),
        sa.Column("validation_method", sa.String(32), nullable=False),
        sa.Column("configuration_json", sa.JSON(), nullable=False),
        sa.Column("results_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_validation_runs_backtest_run_id", "validation_runs", ["backtest_run_id"])
    op.create_index("ix_validation_runs_validation_method", "validation_runs", ["validation_method"])


def downgrade() -> None:
    op.drop_index("ix_validation_runs_validation_method", table_name="validation_runs")
    op.drop_index("ix_validation_runs_backtest_run_id", table_name="validation_runs")
    op.drop_table("validation_runs")
