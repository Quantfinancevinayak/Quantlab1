"""Shared market-data and ingestion records; experiment output comes later."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Date,
    DateTime,
    ForeignKey,
    BigInteger,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Security(Base):
    __tablename__ = "securities"
    __table_args__ = (UniqueConstraint("exchange", "symbol", name="uq_securities_exchange_symbol"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)
    company_name: Mapped[str | None] = mapped_column(String(200))
    exchange: Mapped[str] = mapped_column(String(16), default="NSE")
    isin: Mapped[str | None] = mapped_column(String(12), unique=True)
    instrument_type: Mapped[str] = mapped_column(String(32), default="EQUITY")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    prices: Mapped[list["HistoricalPrice"]] = relationship(back_populates="security")
    constituents: Mapped[list["IndexConstituent"]] = relationship(back_populates="security")


class HistoricalPrice(Base):
    __tablename__ = "historical_prices"
    __table_args__ = (
        UniqueConstraint("security_id", "date", name="uq_historical_price_security_date"),
        Index("ix_historical_prices_date_security", "date", "security_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="CASCADE"), index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    high: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    low: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    close: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    adjusted_close: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    volume: Mapped[int | None] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    security: Mapped[Security] = relationship(back_populates="prices")


class DailyIndicatorSnapshot(Base):
    """Fixed-default indicator values calculated from each day's stored OHLCV bar."""
    __tablename__ = "daily_indicator_snapshots"
    __table_args__ = (
        UniqueConstraint("security_id", "date", name="uq_indicator_snapshot_security_date"),
        Index("ix_indicator_snapshots_date_security", "date", "security_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="CASCADE"), index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    high: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    low: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    close: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    adjusted_close: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    volume: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    daily_return: Mapped[Decimal | None] = mapped_column(Numeric(20, 12))
    sma: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    ema: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    wma: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    rsi: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    macd: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    atr: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    keltner: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    supertrend: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    ichimoku: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    bollinger: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    roc: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    volume_sma: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    momentum: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    stochastic_rsi: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    vwap: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    mfi: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    cmf: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    accumulation_distribution: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    obv: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    cci: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    williams_r: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    stochastic: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    historical_volatility: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    parkinson_volatility: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    relative_strength: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    rs_20: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    rs_55: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    adx: Mapped[Decimal | None] = mapped_column(Numeric(28, 12))
    calculation_version: Mapped[str] = mapped_column(String(32), nullable=False, default="default-v1")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CorporateAction(Base):
    __tablename__ = "corporate_actions"
    __table_args__ = (
        UniqueConstraint("security_id", "date", "action_type", name="uq_corporate_action_security_date_type"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="CASCADE"), index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    action_type: Mapped[str] = mapped_column(String(16), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)


class IndexConstituent(Base):
    __tablename__ = "index_constituents"
    __table_args__ = (
        UniqueConstraint("security_id", "index_name", "valid_from", name="uq_constituent_security_index_from"),
        Index("ix_constituents_index_dates", "index_name", "valid_from", "valid_to"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="CASCADE"), index=True)
    index_name: Mapped[str] = mapped_column(String(100), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)
    data_source: Mapped[str] = mapped_column(String(200), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    security: Mapped[Security] = relationship(back_populates="constituents")


class DataImport(Base):
    __tablename__ = "data_imports"

    id: Mapped[int] = mapped_column(primary_key=True)
    import_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    records_seen: Mapped[int] = mapped_column(Integer, default=0)
    records_written: Mapped[int] = mapped_column(Integer, default=0)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class Strategy(Base):
    __tablename__ = "strategies"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(2000), default="", nullable=False)
    configuration_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class BacktestRun(Base):
    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    strategy_id: Mapped[int] = mapped_column(ForeignKey("strategies.id", ondelete="RESTRICT"), index=True)
    universe: Mapped[str] = mapped_column(String(120), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    rebalance_frequency: Mapped[str] = mapped_column(String(16), nullable=False)
    initial_capital: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    execution_parameters: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    error_message: Mapped[str | None] = mapped_column(String(2000))
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    phase: Mapped[str] = mapped_column(String(80), nullable=False, default="queued", server_default="queued")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BacktestMetric(Base):
    __tablename__ = "backtest_metrics"

    id: Mapped[int] = mapped_column(primary_key=True)
    backtest_run_id: Mapped[int] = mapped_column(
        ForeignKey("backtest_runs.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    cagr: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    sharpe: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    sortino: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    maximum_drawdown: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    calmar: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    volatility: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    win_rate: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    profit_factor: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    turnover: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    total_trades: Mapped[int] = mapped_column(Integer, nullable=False)
    total_return: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))


class DailyPortfolioReturn(Base):
    __tablename__ = "daily_portfolio_returns"
    __table_args__ = (
        UniqueConstraint("backtest_run_id", "date", name="uq_daily_return_run_date"),
        Index("ix_daily_returns_run_date", "backtest_run_id", "date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    backtest_run_id: Mapped[int] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    portfolio_return: Mapped[Decimal] = mapped_column(Numeric(20, 10), nullable=False)
    benchmark_return: Mapped[Decimal | None] = mapped_column(Numeric(20, 10))
    portfolio_value: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    benchmark_value: Mapped[Decimal | None] = mapped_column(Numeric(24, 8))
    drawdown: Mapped[Decimal] = mapped_column(Numeric(20, 10), nullable=False)


class PortfolioPosition(Base):
    __tablename__ = "portfolio_positions"
    __table_args__ = (
        UniqueConstraint("backtest_run_id", "date", "security_id", name="uq_position_run_date_security"),
        Index("ix_positions_run_date", "backtest_run_id", "date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    backtest_run_id: Mapped[int] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), index=True)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="RESTRICT"), index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    entry_price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    market_value: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    portfolio_weight: Mapped[Decimal] = mapped_column(Numeric(20, 10), nullable=False)


class Trade(Base):
    __tablename__ = "trades"
    __table_args__ = (Index("ix_trades_run_date", "backtest_run_id", "trade_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    backtest_run_id: Mapped[int] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), index=True)
    security_id: Mapped[int] = mapped_column(ForeignKey("securities.id", ondelete="RESTRICT"), index=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    side: Mapped[str] = mapped_column(String(4), nullable=False)
    reason: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    reference_price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    execution_price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    gross_notional: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)
    total_costs: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    realized_pnl: Mapped[Decimal | None] = mapped_column(Numeric(24, 8))
    cost_breakdown: Mapped[dict] = mapped_column(JSON, nullable=False)


class ValidationRun(Base):
    __tablename__ = "validation_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    backtest_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("backtest_runs.id", ondelete="CASCADE"), index=True
    )
    validation_method: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    configuration_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    results_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
