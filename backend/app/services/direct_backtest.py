"""YFinance-backed rebalance engine based on the supplied end-to-end example."""

from datetime import date
import logging

import numpy as np
import pandas as pd

from app.research.indicators import IndicatorEngine

logger = logging.getLogger(__name__)


def run_direct_backtest(tickers: list[str], start_date: date, end_date: date,
                        capital: float = 100_000, index: str = "^NSEI",
                        rebalance: str = "3ME") -> dict:
    import yfinance as yf

    tickers = sorted({item.strip().upper() for item in tickers if item.strip()})
    if not tickers:
        raise ValueError("Enter at least one ticker symbol")
    if end_date <= start_date:
        raise ValueError("End date must be after start date")
    benchmark_frame = yf.download(index, start=start_date.isoformat(), end=end_date.isoformat(),
                                   interval="1d", auto_adjust=False, progress=False)
    if benchmark_frame.empty:
        raise ValueError(f"No benchmark data returned for {index}")
    if isinstance(benchmark_frame.columns, pd.MultiIndex):
        benchmark_frame.columns = benchmark_frame.columns.droplevel(1)
    benchmark = benchmark_frame["Close"]
    frames: dict[str, pd.DataFrame] = {}
    skipped_tickers: dict[str, str] = {}
    engine = IndicatorEngine()
    for ticker in tickers:
        try:
            frame = yf.download(ticker, start=start_date.isoformat(), end=end_date.isoformat(),
                                interval="1d", auto_adjust=False, progress=False)
            if frame.empty:
                skipped_tickers[ticker] = "no price data returned"
                continue
            if isinstance(frame.columns, pd.MultiIndex):
                frame.columns = frame.columns.droplevel(1)
            if "Close" not in frame.columns:
                skipped_tickers[ticker] = "download did not include closing prices"
                continue
            frame["pct_change"] = frame["Close"].pct_change(fill_method=None)
            frame["rsi"] = engine.calculate(pd.DataFrame({"close": frame["Close"]}), "RSI", {"period": 14}).round(2)
            bmk = benchmark.reindex(frame.index)
            frame["rs_20"] = ((frame["Close"] / frame["Close"].shift(20)) /
                              (bmk / bmk.shift(20)) - 1).round(4)
            frame["rs_50"] = ((frame["Close"] / frame["Close"].shift(50)) /
                              (bmk / bmk.shift(50)) - 1).round(4)
            usable = frame.dropna(subset=["rsi", "rs_20", "rs_50", "Close"])
            if usable.empty:
                skipped_tickers[ticker] = "insufficient usable history for RSI and relative-strength indicators"
                continue
            frames[ticker] = usable
        except Exception as exc:
            logger.warning("Skipping ticker %s after yfinance/data processing error: %s", ticker, exc)
            skipped_tickers[ticker] = str(exc) or exc.__class__.__name__
    if not frames:
        examples = ", ".join(sorted(skipped_tickers)[:10])
        suffix = "…" if len(skipped_tickers) > 10 else ""
        raise ValueError(
            f"No usable stock price history was returned for any of the {len(tickers)} universe tickers. "
            f"Skipped symbols include: {examples}{suffix}"
        )

    dates = pd.DatetimeIndex(sorted(set().union(*(set(frame.index) for frame in frames.values()))))
    rebalance_dates = dates.to_series().resample(rebalance).last().dropna().tolist()
    histories: dict[str, list[str]] = {}
    return_segments = []
    for pos in range(len(rebalance_dates) - 1):
        entry_date, exit_date = rebalance_dates[pos:pos + 2]
        candidates = []
        for symbol, frame in frames.items():
            history = frame.loc[:entry_date]
            if history.empty:
                continue
            latest = history.iloc[-1]
            if latest["rsi"] > 50 and 0.01 < latest["rs_20"] < 0.25 and 0.01 < latest["rs_50"] < 0.25:
                candidates.append((symbol, float(latest["rsi"]), float(latest["rs_20"]), float(latest["rs_50"])))
        if not candidates:
            histories[f"{entry_date.date()} / {exit_date.date()}"] = []
            continue
        matrix = np.asarray([item[1:] for item in candidates], dtype=float)
        std = matrix.std(axis=0)
        zscores = (matrix - matrix.mean(axis=0)) / np.where(std == 0, 1, std)
        top = sorted(zip(candidates, zscores.sum(axis=1)), key=lambda pair: (-pair[1], pair[0][0]))[:20]
        selected = [item[0][0] for item in top]
        histories[f"{entry_date.date()} / {exit_date.date()}"] = selected
        daily = []
        for symbol in selected:
            frame = frames[symbol]
            future = frame.loc[(frame.index > entry_date) & (frame.index <= exit_date), "Close"]
            if len(future) >= 2:
                daily.append(future.pct_change(fill_method=None).rename(symbol))
        if daily:
            return_segments.append(pd.concat(daily, axis=1).mean(axis=1))
    if not return_segments:
        raise ValueError("No portfolio was generated. No stocks met all entry conditions on a rebalance date.")
    returns = pd.concat(return_segments)
    returns = returns[~returns.index.duplicated(keep="first")].fillna(0)
    equity = float(capital) * (1 + returns).cumprod()
    curve = [{"date": day.date().isoformat(), "portfolio_return": float(returns.loc[day]),
              "portfolio_value": float(equity.loc[day])} for day in returns.index]
    warnings = []
    if skipped_tickers:
        examples = ", ".join(sorted(skipped_tickers)[:10])
        suffix = "…" if len(skipped_tickers) > 10 else ""
        warnings.append(f"Skipped {len(skipped_tickers)} of {len(tickers)} tickers with unavailable or unusable data: {examples}{suffix}")
    return {"equity_curve": curve, "portfolio_history": histories,
            "metrics": {"total_return": float(equity.iloc[-1] / capital - 1),
                        "total_trades": 0, "observations": len(curve)},
            "tickers": list(frames), "skipped_tickers": skipped_tickers,
            "data_warnings": warnings, "benchmark_symbol": index}
