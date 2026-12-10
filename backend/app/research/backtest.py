"""Daily long-only backtester with next-session open fills and cash accounting."""

from dataclasses import dataclass
from datetime import date
import math
from typing import Callable

import numpy as np
import pandas as pd

from app.research.signals import generate_signals
from app.schemas.backtest import BacktestRequest, TransactionCostConfig
from app.schemas.strategy import StrategyDefinition


@dataclass(frozen=True)
class CorporateActionEvent:
    date: date
    action_type: str
    amount: float


@dataclass
class BacktestOutput:
    equity_curve: pd.DataFrame
    positions: pd.DataFrame
    trades: pd.DataFrame
    metrics: dict
    warnings: list[str]


def _normalize(frame: pd.DataFrame) -> pd.DataFrame:
    data = frame.copy()
    data.columns = [str(name).strip().lower().replace(" ", "_") for name in data.columns]
    if "adj_close" in data and "adjusted_close" not in data:
        data["adjusted_close"] = data["adj_close"]
    if not isinstance(data.index, pd.DatetimeIndex):
        data.index = pd.to_datetime(data.index)
    data.index = data.index.date
    if data.index.has_duplicates or not data.index.is_monotonic_increasing:
        raise ValueError("Each security's price index must be unique and sorted")
    for field in ("open", "high", "low", "close"):
        if field not in data:
            raise ValueError(f"Daily OHLC data requires {field}")
        data[field] = pd.to_numeric(data[field], errors="coerce")
    return data


def _restore_split_price_basis(
    prices: dict[str, pd.DataFrame], actions: dict[str, list[CorporateActionEvent]]
) -> dict[str, pd.DataFrame]:
    """Undo provider back-adjustments so each bar has the share basis then in force."""
    restored = {symbol: frame.copy() for symbol, frame in prices.items()}
    for symbol, events in actions.items():
        if symbol not in restored:
            continue
        for event in events:
            if event.action_type.upper() != "SPLIT":
                continue
            ratio = float(event.amount)
            if ratio <= 0:
                raise ValueError(f"Invalid split ratio for {symbol} on {event.date}")
            before_split = restored[symbol].index < event.date
            for column in ("open", "high", "low", "close"):
                restored[symbol].loc[before_split, column] *= ratio
            if "volume" in restored[symbol]:
                # Split adjustment can produce fractional share counts; promote integer
                # provider volumes before assignment (newer pandas rejects upcasting).
                restored[symbol]["volume"] = pd.to_numeric(
                    restored[symbol]["volume"], errors="coerce"
                ).astype("float64")
                restored[symbol].loc[before_split, "volume"] /= ratio
    return restored


def _cost_breakdown(notional: float, side: str, costs: TransactionCostConfig) -> dict[str, float]:
    brokerage = notional * costs.brokerage_bps / 10_000
    if costs.brokerage_cap_rupees is not None:
        brokerage = min(brokerage, costs.brokerage_cap_rupees)
    exchange = notional * costs.exchange_bps / 10_000
    sebi = notional * costs.sebi_bps / 10_000
    stt_bps = costs.stt_buy_bps if side == "BUY" else costs.stt_sell_bps
    stt = notional * stt_bps / 10_000
    stamp = notional * costs.stamp_duty_buy_bps / 10_000 if side == "BUY" else 0.0
    gst = (brokerage + exchange + sebi) * costs.gst_rate
    slippage = notional * costs.slippage_bps / 10_000
    return {
        "brokerage": brokerage,
        "stt": stt,
        "exchange": exchange,
        "sebi": sebi,
        "gst": gst,
        "stamp_duty": stamp,
        "slippage": slippage,
        "total": brokerage + stt + exchange + sebi + gst + stamp + slippage,
    }


def _rebalance_dates(calendar: list[date], frequency: str) -> set[date]:
    selected = set()
    allowed_months = {6, 12} if frequency == "semiannual" else {3, 6, 9, 12}
    for i, day in enumerate(calendar):
        if i < len(calendar) - 1 and day.month in allowed_months and calendar[i + 1].month != day.month:
            selected.add(day)
    return selected


def _portfolio_weights(
    symbols: list[str],
    prices: dict[str, pd.DataFrame],
    decision_date: date,
    request: BacktestRequest,
) -> dict[str, float]:
    if not symbols:
        return {}
    symbols = sorted(symbols)
    if request.maximum_holdings is not None:
        symbols = symbols[: request.maximum_holdings]
    risk: dict[str, float] = {}
    for symbol in symbols:
        closes = prices[symbol].loc[:decision_date, "close"]
        returns = closes.pct_change(fill_method=None).dropna().tail(request.volatility_lookback)
        risk[symbol] = float(returns.std(ddof=1)) if len(returns) >= 2 else float("nan")
    valid = [s for s in symbols if np.isfinite(risk[s]) and risk[s] > 0]
    if request.allocation_method == "equal_weight" or not valid:
        raw = {s: 1.0 for s in symbols}
    elif request.allocation_method == "inverse_volatility":
        raw = {s: 1.0 / risk[s] if s in valid else 0.0 for s in symbols}
        if sum(raw.values()) == 0:
            raw = {s: 1.0 for s in symbols}
    else:
        raw = {s: risk[s] if s in valid else 0.0 for s in symbols}
        if sum(raw.values()) == 0:
            raw = {s: 1.0 for s in symbols}
    invest_fraction = 1.0 - request.cash_allocation
    total = sum(raw.values())
    uncapped = set(symbols)
    weights = {s: 0.0 for s in symbols}
    remaining = invest_fraction
    while uncapped and remaining > 1e-12:
        denominator = sum(raw[s] for s in uncapped)
        if denominator <= 0:
            break
        over = [
            s for s in uncapped
            if remaining * raw[s] / denominator > request.maximum_stock_weight
        ]
        if not over:
            for symbol in uncapped:
                weights[symbol] = remaining * raw[symbol] / denominator
            break
        for symbol in over:
            weights[symbol] = request.maximum_stock_weight
            remaining -= weights[symbol]
            uncapped.remove(symbol)
    return weights


def _metrics(curve: pd.DataFrame, trades: pd.DataFrame, initial: float) -> dict:
    values = curve["portfolio_value"].astype(float)
    returns = curve["portfolio_return"].astype(float)
    first, last = values.iloc[0], values.iloc[-1]
    elapsed_days = max((curve.index[-1] - curve.index[0]).days, 0)
    years = elapsed_days / 365.25
    cagr = (last / initial) ** (1 / years) - 1 if years > 0 and last > 0 else None
    volatility = float(returns.std(ddof=1) * math.sqrt(252)) if len(returns) > 1 else None
    sharpe = (
        float(returns.mean() / returns.std(ddof=1) * math.sqrt(252))
        if len(returns) > 1 and returns.std(ddof=1) > 0 else None
    )
    downside = np.minimum(returns.to_numpy(), 0)
    downside_deviation = float(np.sqrt(np.mean(np.square(downside)))) if len(downside) else 0.0
    sortino = float(returns.mean() * 252 / (downside_deviation * math.sqrt(252))) if downside_deviation > 0 else None
    drawdown = values / values.cummax() - 1
    maximum_drawdown = float(drawdown.min())
    calmar = float(cagr / abs(maximum_drawdown)) if cagr is not None and maximum_drawdown < 0 else None
    realized = trades.loc[trades["realized_pnl"].notna(), "realized_pnl"].astype(float) if len(trades) else pd.Series(dtype=float)
    wins, losses = realized[realized > 0], realized[realized < 0]
    profit_factor = float(wins.sum() / abs(losses.sum())) if len(losses) else None
    gross_turnover = float(trades["gross_notional"].sum()) if len(trades) else 0.0
    average_value = float(values.mean()) if len(values) else initial
    return {
        "cagr": float(cagr) if cagr is not None else None,
        "sharpe": sharpe,
        "sortino": sortino,
        "maximum_drawdown": maximum_drawdown,
        "calmar": calmar,
        "volatility": volatility,
        "win_rate": float(len(wins) / len(realized)) if len(realized) else None,
        "profit_factor": profit_factor,
        "turnover": gross_turnover / average_value if average_value > 0 else None,
        "total_trades": int(len(trades)),
        "total_return": float(last / initial - 1),
    }


def run_backtest(
    strategy: StrategyDefinition,
    prices_by_symbol: dict[str, pd.DataFrame],
    request: BacktestRequest,
    benchmark_close: pd.Series | None = None,
    actions_by_symbol: dict[str, list[CorporateActionEvent]] | None = None,
    prices_split_adjusted: bool = True,
    universe_by_date: dict[date, set[str]] | None = None,
    persist_daily_positions: bool | None = None,
    indicator_values_by_symbol: dict[str, pd.DataFrame] | None = None,
    selected_by_date: dict[date, set[str]] | None = None,
    rebalance_dates_override: set[date] | None = None,
    calendar_override: list[date] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> BacktestOutput:
    """Simulate long-only positions. Signals at close t can fill no earlier than open t+1."""
    if persist_daily_positions is None:
        persist_daily_positions = request.persist_daily_positions
    if not prices_by_symbol:
        raise ValueError("At least one symbol with daily prices is required")
    prices = {
        symbol: _normalize(frame).loc[lambda frame: frame.index <= request.end_date].copy()
        for symbol, frame in prices_by_symbol.items()
    }
    prices = {
        symbol: frame for symbol, frame in prices.items()
        if ((frame.index >= request.start_date) & (frame.index <= request.end_date)).any()
    }
    if not prices:
        raise ValueError("No prices fall within the requested backtest period")
    for symbol, frame in prices.items():
        if frame["close"].notna().sum() < 2:
            raise ValueError(f"{symbol} has fewer than two usable closes in the requested period")

    actions_by_symbol = actions_by_symbol or {}
    events_by_date: dict[date, list[tuple[str, CorporateActionEvent]]] = {}
    for symbol, events in actions_by_symbol.items():
        for event in events:
            events_by_date.setdefault(event.date, []).append((symbol, event))
    if prices_split_adjusted:
        prices = _restore_split_price_basis(prices, actions_by_symbol)
    signals = {
        symbol: generate_signals(
            strategy, frame, benchmark_close,
            indicator_values={
                str(name): values
                for name, values in indicator_values_by_symbol.get(symbol, pd.DataFrame()).items()
            } if indicator_values_by_symbol and symbol in indicator_values_by_symbol else None,
        )
        for symbol, frame in prices.items()
    }
    entry_dates = {
        symbol: set(signal.entries.index[signal.entries.to_numpy(dtype=bool)])
        for symbol, signal in signals.items()
    }
    exit_dates = {
        symbol: set(signal.exits.index[signal.exits.to_numpy(dtype=bool)])
        for symbol, signal in signals.items()
    }
    history_calendar = sorted(set().union(*(set(frame.index) for frame in prices.values())))
    calendar = sorted(set(calendar_override) if calendar_override is not None else set().union(*(
        set(frame.index[(frame.index >= request.start_date) & (frame.index <= request.end_date)])
        for frame in prices.values()
    )))
    if len(calendar) < 2:
        raise ValueError("Backtest requires at least two trading sessions")
    # The daily simulation revisits every symbol on every session. Align OHLC
    # once so the hot loop uses compact numpy arrays rather than allocating a
    # pandas Series for each scalar `.loc` call (or a large per-row Python map).
    bars_by_symbol = {
        symbol: frame.reindex(calendar)[["open", "close"]].to_numpy(copy=False)
        for symbol, frame in prices.items()
    }
    rebalance_dates = rebalance_dates_override or _rebalance_dates(history_calendar, request.rebalance_frequency)
    warnings: list[str] = []
    if strategy.universe.survivorship_biased:
        warnings.append("Universe is survivorship-biased current membership.")
    if strategy.universe.completeness == "incomplete_user_seed":
        warnings.append("Universe seed is incomplete; supplied list has 498 symbols.")
    if benchmark_close is None:
        warnings.append("No benchmark series was supplied.")

    cash = float(request.initial_capital)
    holdings: dict[str, float] = {}
    average_cost: dict[str, float] = {}
    last_close: dict[str, float] = {}
    pending_exits: set[str] = set()
    trade_rows: list[dict] = []
    position_rows: list[dict] = []
    daily_rows: list[dict] = []
    gross_turnover = 0.0

    def record_trade(symbol: str, side: str, reason: str, quantity: float, reference: float, day: date) -> float:
        nonlocal cash, gross_turnover
        notional = quantity * reference
        costs = _cost_breakdown(notional, side, request.transaction_costs)
        slip = request.transaction_costs.slippage_bps / 10_000
        execution = reference * (1 + slip if side == "BUY" else 1 - slip)
        prior_quantity = holdings.get(symbol, 0.0)
        realized_pnl = None
        if side == "BUY":
            cash -= notional + costs["total"]
            new_quantity = prior_quantity + quantity
            average_cost[symbol] = (
                average_cost.get(symbol, 0.0) * prior_quantity + notional + costs["total"]
            ) / new_quantity
            holdings[symbol] = new_quantity
        else:
            realized_pnl = quantity * (reference - costs["total"] / quantity - average_cost.get(symbol, reference))
            cash += notional - costs["total"]
            remaining = prior_quantity - quantity
            if remaining <= 1e-8:
                holdings.pop(symbol, None)
                average_cost.pop(symbol, None)
            else:
                holdings[symbol] = remaining
        gross_turnover += notional
        trade_rows.append({
            "date": day, "symbol": symbol, "side": side, "reason": reason,
            "quantity": quantity, "reference_price": reference, "execution_price": execution,
            "gross_notional": notional, "total_costs": costs["total"],
            "realized_pnl": realized_pnl, "cost_breakdown": costs,
        })
        return costs["total"]

    progress_interval = max(1, len(calendar) // 40)
    for index, day in enumerate(calendar):
        if progress_callback and (index % progress_interval == 0 or index == len(calendar) - 1):
            progress_callback(index + 1, len(calendar))
        decision_date = calendar[index - 1] if index > 0 else next(
            (candidate for candidate in reversed(history_calendar) if candidate < day), None
        )
        open_prices: dict[str, float] = {}
        close_prices: dict[str, float] = {}
        for symbol, bars in bars_by_symbol.items():
            open_value, close_value = bars[index]
            if pd.notna(open_value) and open_value > 0:
                open_prices[symbol] = float(open_value)
            if pd.notna(close_value) and close_value > 0:
                close_prices[symbol] = float(close_value)

        # Carry forward actions from the prior close, before today's open trades.
        for symbol, event in events_by_date.get(day, ()):
            if event.action_type.upper() == "DIVIDEND" and holdings.get(symbol, 0) > 0:
                cash += holdings[symbol] * float(event.amount)
            elif event.action_type.upper() == "SPLIT" and holdings.get(symbol, 0) > 0:
                ratio = float(event.amount)
                if ratio <= 0:
                    raise ValueError(f"Invalid split ratio for {symbol} on {day}")
                holdings[symbol] *= ratio
                average_cost[symbol] /= ratio

        if decision_date is not None:
            for symbol in prices:
                if decision_date in exit_dates[symbol]:
                    pending_exits.add(symbol)

        # Exit conditions can trigger on any close; the resulting sale is next-session only.
        for symbol in sorted(pending_exits):
            quantity = holdings.get(symbol, 0.0)
            reference = open_prices.get(symbol)
            if quantity <= 0:
                pending_exits.discard(symbol)
            elif reference is not None:
                record_trade(symbol, "SELL", "EXIT_SIGNAL", quantity, reference, day)
                pending_exits.discard(symbol)
            elif day == calendar[-1]:
                warnings.append(f"Could not execute pending exit for {symbol}: no next-session open.")

        # Initial portfolio formation uses the last available signal before the requested start.
        if decision_date is not None and (index == 0 or decision_date in rebalance_dates):
            candidates = []
            eligible_symbols = (
                universe_by_date.get(decision_date, set()) if universe_by_date is not None
                else set(prices)
            )
            for symbol in prices:
                if symbol not in eligible_symbols:
                    continue
                if selected_by_date is not None and symbol not in selected_by_date.get(decision_date, set()):
                    continue
                if decision_date in entry_dates[symbol] and decision_date not in exit_dates[symbol]:
                    candidates.append(symbol)
            weights = _portfolio_weights(candidates, prices, decision_date, request)
            target = set(weights)
            # Remove names no longer selected; these orders use today's open.
            for symbol in sorted(set(holdings) - target):
                reference = open_prices.get(symbol)
                if reference is not None:
                    record_trade(symbol, "SELL", "REBALANCE_REMOVE", holdings[symbol], reference, day)
                else:
                    warnings.append(f"Could not rebalance out of {symbol} on {day}: no open price.")

            open_equity = cash + sum(
                quantity * open_prices.get(symbol, last_close.get(symbol, 0.0))
                for symbol, quantity in holdings.items()
            )
            # Sell overweight positions before buying, leaving cash available for orders.
            for symbol in sorted(target & set(holdings)):
                reference = open_prices.get(symbol)
                if reference is None:
                    warnings.append(f"Could not rebalance {symbol} on {day}: no open price.")
                    continue
                current_value = holdings[symbol] * reference
                target_value = max(open_equity, 0.0) * weights[symbol]
                excess = current_value - target_value
                if excess > reference:
                    quantity = min(holdings[symbol], excess / reference)
                    if not request.allow_fractional_shares:
                        quantity = math.floor(quantity)
                    if quantity > 0:
                        record_trade(symbol, "SELL", "REBALANCE_TRIM", quantity, reference, day)

            # Buy underweight names in deterministic symbol order; never spend cash not available.
            for symbol in sorted(target):
                reference = open_prices.get(symbol)
                if reference is None:
                    warnings.append(f"Could not buy/rebalance {symbol} on {day}: no open price.")
                    continue
                existing = holdings.get(symbol, 0.0)
                target_value = max(open_equity, 0.0) * weights[symbol]
                gap = target_value - existing * reference
                if gap <= reference:
                    continue
                max_quantity = min(gap / reference, cash / reference)
                quantity = max_quantity if request.allow_fractional_shares else math.floor(max_quantity)
                while quantity > 0:
                    fee = _cost_breakdown(quantity * reference, "BUY", request.transaction_costs)["total"]
                    if quantity * reference + fee <= cash + 1e-8:
                        break
                    quantity = quantity / 2 if request.allow_fractional_shares else quantity - 1
                    if request.allow_fractional_shares and quantity * reference < 0.01:
                        quantity = 0
                if quantity > 0:
                    record_trade(symbol, "BUY", "REBALANCE_ENTRY", quantity, reference, day)

        last_close.update(close_prices)
        if request.liquidate_at_end and day == calendar[-1]:
            for symbol in sorted(tuple(holdings)):
                reference = close_prices.get(symbol, last_close.get(symbol))
                if reference is not None and reference > 0:
                    record_trade(symbol, "SELL", "WALK_FORWARD_LIQUIDATION", holdings[symbol], reference, day)
                else:
                    warnings.append(f"Could not liquidate {symbol} at the end of the backtest: no usable close.")
        for symbol, quantity in holdings.items():
            if symbol not in close_prices and symbol in last_close and quantity > 0:
                warnings.append(f"{symbol} has no close on {day}; portfolio value uses its last observed close.")
        equity = cash + sum(
            quantity * last_close.get(symbol, 0.0) for symbol, quantity in holdings.items()
        )
        if equity < -1e-6:
            raise RuntimeError(f"Portfolio cash/equity became negative on {day}")
        daily_rows.append({"date": day, "portfolio_value": equity})
        if persist_daily_positions:
            for symbol, quantity in sorted(holdings.items()):
                price = last_close.get(symbol)
                if price is None or price <= 0:
                    continue
                position_rows.append({
                    "date": day, "symbol": symbol, "quantity": quantity,
                    "entry_price": average_cost.get(symbol, price),
                    "market_value": quantity * price,
                    "portfolio_weight": quantity * price / equity if equity > 0 else 0.0,
                })

    final_day = calendar[-1]
    if final_day in rebalance_dates and any(
        final_day in entry_dates[symbol]
        for symbol in prices
    ):
        warnings.append("Final-session rebalance entries could not execute because no later session was supplied.")
    if holdings and any(
        final_day in exit_dates[symbol]
        for symbol in holdings
    ):
        warnings.append("Final-session exit signals could not execute because no later session was supplied.")
    if pending_exits:
        warnings.append("One or more exit orders remained unfilled at the end of available data.")

    curve = pd.DataFrame(daily_rows).set_index("date")
    curve["portfolio_return"] = curve["portfolio_value"].pct_change(fill_method=None)
    curve.iloc[0, curve.columns.get_loc("portfolio_return")] = curve["portfolio_value"].iloc[0] / request.initial_capital - 1
    peak = np.maximum(curve["portfolio_value"].cummax().to_numpy(), float(request.initial_capital))
    curve["drawdown"] = curve["portfolio_value"].to_numpy() / peak - 1
    curve["benchmark_value"] = np.nan
    curve["benchmark_return"] = np.nan
    if benchmark_close is not None:
        benchmark = benchmark_close.copy()
        if not isinstance(benchmark.index, pd.DatetimeIndex):
            benchmark.index = pd.to_datetime(benchmark.index)
        benchmark.index = benchmark.index.date
        benchmark = pd.to_numeric(benchmark, errors="coerce").reindex(curve.index).ffill()
        if benchmark.notna().any():
            first_benchmark = float(benchmark.dropna().iloc[0])
            benchmark_values = request.initial_capital * benchmark / first_benchmark
            curve["benchmark_value"] = benchmark_values
            curve["benchmark_return"] = benchmark_values.pct_change(fill_method=None)
            first_valid = curve["benchmark_value"].first_valid_index()
            if first_valid is not None:
                curve.loc[first_valid, "benchmark_return"] = 0.0

    trades = pd.DataFrame(trade_rows, columns=[
        "date", "symbol", "side", "reason", "quantity", "reference_price",
        "execution_price", "gross_notional", "total_costs", "realized_pnl", "cost_breakdown",
    ])
    positions = pd.DataFrame(position_rows, columns=[
        "date", "symbol", "quantity", "entry_price", "market_value", "portfolio_weight",
    ])
    result_metrics = _metrics(curve, trades, request.initial_capital)
    result_metrics["gross_turnover"] = gross_turnover
    return BacktestOutput(curve, positions, trades, result_metrics, sorted(set(warnings)))
