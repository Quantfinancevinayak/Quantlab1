"""Track backtest progress, cancellation, and execution timing."""

from alembic import op
import sqlalchemy as sa


revision = "0008_backtest_lifecycle"
down_revision = "0007_historical_volume_bigint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("backtest_runs", sa.Column("progress", sa.Integer(), server_default="0", nullable=False))
    op.add_column("backtest_runs", sa.Column("phase", sa.String(length=80), server_default="queued", nullable=False))
    op.add_column("backtest_runs", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("backtest_runs", sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE backtest_runs SET progress = 100, phase = status WHERE status IN ('completed', 'failed')")


def downgrade() -> None:
    op.drop_column("backtest_runs", "cancel_requested_at")
    op.drop_column("backtest_runs", "started_at")
    op.drop_column("backtest_runs", "phase")
    op.drop_column("backtest_runs", "progress")
