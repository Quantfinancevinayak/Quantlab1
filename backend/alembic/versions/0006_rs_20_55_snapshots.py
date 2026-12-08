"""Persist 20- and 55-session benchmark-relative strength indicators."""

from alembic import op
import sqlalchemy as sa


revision = "0006_rs_20_55_snapshots"
down_revision = "0005_daily_indicator_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("daily_indicator_snapshots", sa.Column("rs_20", sa.Numeric(28, 12), nullable=True))
    op.add_column("daily_indicator_snapshots", sa.Column("rs_55", sa.Numeric(28, 12), nullable=True))


def downgrade() -> None:
    op.drop_column("daily_indicator_snapshots", "rs_55")
    op.drop_column("daily_indicator_snapshots", "rs_20")
