"""Create shared market data, constituent history and import tracking tables."""

from alembic import op
import sqlalchemy as sa

revision = "0001_market_data"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "securities",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("company_name", sa.String(200)),
        sa.Column("exchange", sa.String(16), nullable=False),
        sa.Column("isin", sa.String(12)),
        sa.Column("instrument_type", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("exchange", "symbol", name="uq_securities_exchange_symbol"),
        sa.UniqueConstraint("isin", name="uq_securities_isin"),
    )
    op.create_index("ix_securities_symbol", "securities", ["symbol"])

    op.create_table(
        "historical_prices",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(20, 8)),
        sa.Column("high", sa.Numeric(20, 8)),
        sa.Column("low", sa.Numeric(20, 8)),
        sa.Column("close", sa.Numeric(20, 8)),
        sa.Column("adjusted_close", sa.Numeric(20, 8)),
        sa.Column("volume", sa.Integer()),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("ingested_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("security_id", "date", name="uq_historical_price_security_date"),
    )
    op.create_index("ix_historical_prices_security_id", "historical_prices", ["security_id"])
    op.create_index("ix_historical_prices_date_security", "historical_prices", ["date", "security_id"])

    op.create_table(
        "corporate_actions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("action_type", sa.String(16), nullable=False),
        sa.Column("amount", sa.Numeric(20, 8), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.UniqueConstraint("security_id", "date", "action_type", name="uq_corporate_action_security_date_type"),
    )
    op.create_index("ix_corporate_actions_security_id", "corporate_actions", ["security_id"])

    op.create_table(
        "index_constituents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("security_id", sa.Integer(), sa.ForeignKey("securities.id", ondelete="CASCADE"), nullable=False),
        sa.Column("index_name", sa.String(100), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date()),
        sa.Column("data_source", sa.String(200), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("security_id", "index_name", "valid_from", name="uq_constituent_security_index_from"),
    )
    op.create_index("ix_index_constituents_security_id", "index_constituents", ["security_id"])
    op.create_index("ix_constituents_index_dates", "index_constituents", ["index_name", "valid_from", "valid_to"])

    op.create_table(
        "data_imports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("import_type", sa.String(32), nullable=False),
        sa.Column("source", sa.String(200), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("records_seen", sa.Integer(), nullable=False),
        sa.Column("records_written", sa.Integer(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
    )
    op.create_index("ix_data_imports_status", "data_imports", ["status"])


def downgrade() -> None:
    op.drop_index("ix_data_imports_status", table_name="data_imports")
    op.drop_table("data_imports")
    op.drop_index("ix_constituents_index_dates", table_name="index_constituents")
    op.drop_index("ix_index_constituents_security_id", table_name="index_constituents")
    op.drop_table("index_constituents")
    op.drop_index("ix_corporate_actions_security_id", table_name="corporate_actions")
    op.drop_table("corporate_actions")
    op.drop_index("ix_historical_prices_date_security", table_name="historical_prices")
    op.drop_index("ix_historical_prices_security_id", table_name="historical_prices")
    op.drop_table("historical_prices")
    op.drop_index("ix_securities_symbol", table_name="securities")
    op.drop_table("securities")
