"""Allow large exchange volume values."""

from alembic import op
import sqlalchemy as sa


revision = "0007_historical_volume_bigint"
down_revision = "0006_rs_20_55_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "historical_prices", "volume",
        existing_type=sa.Integer(), type_=sa.BigInteger(), existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "historical_prices", "volume",
        existing_type=sa.BigInteger(), type_=sa.Integer(), existing_nullable=True,
    )
