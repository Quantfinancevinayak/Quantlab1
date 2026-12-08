"""Causal daily-bar indicator calculations and an extensible registry."""

from collections.abc import Callable

import numpy as np
import pandas as pd


def _columns(frame: pd.DataFrame) -> pd.DataFrame:
    result = frame.copy()
    result.columns = [str(column).strip().lower().replace(" ", "_") for column in result.columns]
    if "adj_close" in result and "adjusted_close" not in result:
        result["adjusted_close"] = result["adj_close"]
    return result


def _period(params: dict, key: str = "period", default: int = 14) -> int:
    value = params.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{key} must be a positive integer")
    return value


def _require(data: pd.DataFrame, *names: str) -> None:
    missing = [name for name in names if name not in data]
    if missing:
        raise ValueError(f"Indicator requires columns: {', '.join(missing)}")


def _wilder(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()


def sma(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    _require(data, "close")
    return data["close"].rolling(period, min_periods=period).mean()


def ema(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    _require(data, "close")
    return data["close"].ewm(span=period, min_periods=period, adjust=False).mean()


def wma(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    _require(data, "close")
    weights = np.arange(1, period + 1, dtype=float)
    return data["close"].rolling(period, min_periods=period).apply(
        lambda values: float(np.dot(values, weights) / weights.sum()), raw=True
    )


def rsi(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=14)
    _require(data, "close")
    delta = data["close"].diff()
    avg_gain = _wilder(delta.clip(lower=0), period)
    avg_loss = _wilder(-delta.clip(upper=0), period)
    rs = avg_gain / avg_loss
    result = 100 - 100 / (1 + rs)
    result = result.mask((avg_loss == 0) & (avg_gain > 0), 100)
    return result.mask((avg_loss == 0) & (avg_gain == 0), 50)


def macd(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    fast = _period(params, "fast", 12)
    slow = _period(params, "slow", 26)
    signal = _period(params, "signal", 9)
    if fast >= slow:
        raise ValueError("MACD fast period must be less than slow period")
    _require(data, "close")
    line = data["close"].ewm(span=fast, min_periods=fast, adjust=False).mean() - data["close"].ewm(
        span=slow, min_periods=slow, adjust=False
    ).mean()
    signal_line = line.ewm(span=signal, min_periods=signal, adjust=False).mean()
    component = params.get("component", "histogram")
    if component == "line":
        return line
    if component == "signal":
        return signal_line
    if component == "histogram":
        return line - signal_line
    raise ValueError("MACD component must be line, signal, or histogram")


def _true_range(data: pd.DataFrame) -> pd.Series:
    previous = data["close"].shift(1)
    return pd.concat(
        [data["high"] - data["low"], (data["high"] - previous).abs(),
         (data["low"] - previous).abs()], axis=1
    ).max(axis=1)


def atr(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=14)
    _require(data, "high", "low", "close")
    return _wilder(_true_range(data), period)


def keltner(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, "period", 20)
    atr_period = _period(params, "atr_period", 10)
    multiplier = params.get("multiplier", 2.0)
    if isinstance(multiplier, bool) or not isinstance(multiplier, (int, float)) or multiplier <= 0:
        raise ValueError("multiplier must be positive")
    _require(data, "high", "low", "close")
    middle = data["close"].ewm(span=period, min_periods=period, adjust=False).mean()
    range_value = _wilder(_true_range(data), atr_period)
    bands = {"upper": middle + multiplier * range_value, "middle": middle,
             "lower": middle - multiplier * range_value}
    component = params.get("component", "upper")
    if component not in bands:
        raise ValueError("Keltner component must be upper, middle, or lower")
    return bands[component]


def supertrend(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, "period", 10)
    multiplier = params.get("multiplier", 3.0)
    if isinstance(multiplier, bool) or not isinstance(multiplier, (int, float)) or multiplier <= 0:
        raise ValueError("multiplier must be positive")
    _require(data, "high", "low", "close")
    midpoint = (data["high"] + data["low"]) / 2
    volatility = _wilder(_true_range(data), period)
    upper = (midpoint + multiplier * volatility).to_numpy()
    lower = (midpoint - multiplier * volatility).to_numpy()
    close = data["close"].to_numpy()
    final_upper, final_lower = upper.copy(), lower.copy()
    direction = np.ones(len(data), dtype=float)
    line = np.full(len(data), np.nan)
    for i in range(1, len(data)):
        if np.isnan(upper[i]):
            continue
        if not np.isnan(final_upper[i - 1]) and (
            upper[i] >= final_upper[i - 1] or close[i - 1] <= final_upper[i - 1]
        ):
            final_upper[i] = final_upper[i - 1]
        if not np.isnan(final_lower[i - 1]) and (
            lower[i] <= final_lower[i - 1] or close[i - 1] >= final_lower[i - 1]
        ):
            final_lower[i] = final_lower[i - 1]
        if direction[i - 1] < 0 and close[i] > final_upper[i - 1]:
            direction[i] = 1
        elif direction[i - 1] > 0 and close[i] < final_lower[i - 1]:
            direction[i] = -1
        else:
            direction[i] = direction[i - 1]
        line[i] = final_lower[i] if direction[i] > 0 else final_upper[i]
    if params.get("component", "line") == "direction":
        return pd.Series(direction, index=data.index).where(volatility.notna())
    if params.get("component", "line") == "line":
        return pd.Series(line, index=data.index)
    raise ValueError("Supertrend component must be line or direction")


def ichimoku(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    conversion_period = _period(params, "conversion", 9)
    base_period = _period(params, "base", 26)
    span_b_period = _period(params, "span_b", 52)
    displacement = _period(params, "displacement", 26)
    _require(data, "high", "low")

    def midpoint(window: int) -> pd.Series:
        high = data["high"].rolling(window, min_periods=window).max()
        low = data["low"].rolling(window, min_periods=window).min()
        return (high + low) / 2

    conversion = midpoint(conversion_period)
    base = midpoint(base_period)
    components = {
        "conversion": conversion,
        "base": base,
        # These are the cloud values visible today, sourced from past calculations.
        "span_a": ((conversion + base) / 2).shift(displacement),
        "span_b": midpoint(span_b_period).shift(displacement),
    }
    component = params.get("component", "conversion")
    if component not in components:
        raise ValueError("Ichimoku component must be conversion, base, span_a, or span_b")
    return components[component]


def bollinger(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    deviations = params.get("std_dev", 2.0)
    if isinstance(deviations, bool) or not isinstance(deviations, (int, float)) or deviations <= 0:
        raise ValueError("std_dev must be positive")
    _require(data, "close")
    mean = data["close"].rolling(period, min_periods=period).mean()
    std = data["close"].rolling(period, min_periods=period).std(ddof=0)
    component = params.get("component", "upper")
    bands = {"upper": mean + deviations * std, "middle": mean, "lower": mean - deviations * std}
    if component not in bands:
        raise ValueError("Bollinger component must be upper, middle, or lower")
    return bands[component]


def roc(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=12)
    _require(data, "close")
    return data["close"].pct_change(periods=period, fill_method=None) * 100


def momentum(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=10)
    _require(data, "close")
    return data["close"] - data["close"].shift(period)


def volume_sma(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    _require(data, "volume")
    return data["volume"].rolling(period, min_periods=period).mean()


def rolling_vwap(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    """Rolling VWAP proxy; daily bars cannot reconstruct intraday session VWAP."""
    period = _period(params, default=20)
    _require(data, "high", "low", "close", "volume")
    typical = (data["high"] + data["low"] + data["close"]) / 3
    weighted = (typical * data["volume"]).rolling(period, min_periods=period).sum()
    volume = data["volume"].rolling(period, min_periods=period).sum()
    return weighted / volume.replace(0, np.nan)


def money_flow_index(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=14)
    _require(data, "high", "low", "close", "volume")
    typical = (data["high"] + data["low"] + data["close"]) / 3
    flow = typical * data["volume"]
    change = typical.diff()
    positive = flow.where(change > 0, 0).rolling(period, min_periods=period).sum()
    negative = flow.where(change < 0, 0).rolling(period, min_periods=period).sum()
    ratio = positive / negative.replace(0, np.nan)
    value = 100 - 100 / (1 + ratio)
    value = value.mask((negative == 0) & (positive > 0), 100)
    return value.mask((negative == 0) & (positive == 0), 50)


def chaikin_money_flow(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    _require(data, "high", "low", "close", "volume")
    spread = (data["high"] - data["low"]).replace(0, np.nan)
    multiplier = ((data["close"] - data["low"]) - (data["high"] - data["close"])) / spread
    flow = multiplier * data["volume"]
    volume = data["volume"].rolling(period, min_periods=period).sum().replace(0, np.nan)
    return flow.rolling(period, min_periods=period).sum() / volume


def accumulation_distribution(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    _require(data, "high", "low", "close", "volume")
    spread = (data["high"] - data["low"]).replace(0, np.nan)
    multiplier = ((data["close"] - data["low"]) - (data["high"] - data["close"])) / spread
    return (multiplier.fillna(0) * data["volume"]).cumsum()


def obv(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    _require(data, "close", "volume")
    return (np.sign(data["close"].diff()).fillna(0) * data["volume"]).cumsum()


def cci(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    _require(data, "high", "low", "close")
    typical = (data["high"] + data["low"] + data["close"]) / 3
    mean = typical.rolling(period, min_periods=period).mean()
    deviation = typical.rolling(period, min_periods=period).apply(
        lambda values: np.mean(np.abs(values - np.mean(values))), raw=True
    )
    return (typical - mean) / (0.015 * deviation.replace(0, np.nan))


def williams_r(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=14)
    _require(data, "high", "low", "close")
    high = data["high"].rolling(period, min_periods=period).max()
    low = data["low"].rolling(period, min_periods=period).min()
    return -100 * (high - data["close"]) / (high - low).replace(0, np.nan)


def stochastic(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period, smooth = _period(params, "period", 14), _period(params, "smooth", 3)
    _require(data, "high", "low", "close")
    high = data["high"].rolling(period, min_periods=period).max()
    low = data["low"].rolling(period, min_periods=period).min()
    k = 100 * (data["close"] - low) / (high - low).replace(0, np.nan)
    component = params.get("component", "k")
    if component == "k":
        return k
    if component == "d":
        return k.rolling(smooth, min_periods=smooth).mean()
    raise ValueError("Stochastic component must be k or d")


def stochastic_rsi(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    rsi_period = _period(params, "rsi_period", 14)
    stoch_period = _period(params, "stoch_period", 14)
    smooth_k = _period(params, "smooth_k", 3)
    smooth_d = _period(params, "smooth_d", 3)
    value = rsi(data, {"period": rsi_period})
    lowest = value.rolling(stoch_period, min_periods=stoch_period).min()
    highest = value.rolling(stoch_period, min_periods=stoch_period).max()
    raw = 100 * (value - lowest) / (highest - lowest).replace(0, np.nan)
    k = raw.rolling(smooth_k, min_periods=smooth_k).mean()
    component = params.get("component", "k")
    if component == "raw":
        return raw
    if component == "k":
        return k
    if component == "d":
        return k.rolling(smooth_d, min_periods=smooth_d).mean()
    raise ValueError("Stochastic RSI component must be raw, k, or d")


def historical_volatility(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    _require(data, "close")
    returns = np.log(data["close"] / data["close"].shift(1))
    return returns.rolling(period, min_periods=period).std(ddof=1) * np.sqrt(252)


def parkinson_volatility(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=20)
    _require(data, "high", "low")
    daily = np.log(data["high"] / data["low"]).pow(2) / (4 * np.log(2))
    return np.sqrt(daily.rolling(period, min_periods=period).mean() * 252)


def relative_strength(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=55)
    _require(data, "close")
    if benchmark is None:
        raise ValueError("RELATIVE_STRENGTH requires a benchmark close series")
    benchmark_return = benchmark.reindex(data.index) / benchmark.reindex(data.index).shift(period)
    return data["close"] / data["close"].shift(period) / benchmark_return - 1


def adx(data: pd.DataFrame, params: dict, benchmark: pd.Series | None = None) -> pd.Series:
    period = _period(params, default=14)
    _require(data, "high", "low", "close")
    up, down = data["high"].diff(), -data["low"].diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    smoothed_tr = _wilder(_true_range(data), period)
    plus_di = 100 * _wilder(plus_dm, period) / smoothed_tr
    minus_di = 100 * _wilder(minus_dm, period) / smoothed_tr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return _wilder(dx, period)


INDICATORS: dict[str, tuple[Callable, dict]] = {
    "SMA": (sma, {"period": 20}), "EMA": (ema, {"period": 20}), "WMA": (wma, {"period": 20}),
    "RSI": (rsi, {"period": 14}),
    "MACD": (macd, {"fast": 12, "slow": 26, "signal": 9, "component": "histogram"}),
    "ATR": (atr, {"period": 14}),
    "KELTNER": (keltner, {"period": 20, "atr_period": 10, "multiplier": 2.0, "component": "upper"}),
    "SUPERTREND": (supertrend, {"period": 10, "multiplier": 3.0, "component": "line"}),
    "ICHIMOKU": (ichimoku, {"conversion": 9, "base": 26, "span_b": 52, "displacement": 26, "component": "conversion"}),
    "BOLLINGER": (bollinger, {"period": 20, "std_dev": 2.0, "component": "upper"}),
    "ROC": (roc, {"period": 12}), "VOLUME_SMA": (volume_sma, {"period": 20}),
    "MOMENTUM": (momentum, {"period": 10}),
    "STOCHASTIC_RSI": (stochastic_rsi, {"rsi_period": 14, "stoch_period": 14, "smooth_k": 3, "smooth_d": 3, "component": "k"}),
    "VWAP": (rolling_vwap, {"period": 20}), "MFI": (money_flow_index, {"period": 14}),
    "CMF": (chaikin_money_flow, {"period": 20}),
    "ACCUMULATION_DISTRIBUTION": (accumulation_distribution, {}),
    "OBV": (obv, {}), "CCI": (cci, {"period": 20}), "WILLIAMS_R": (williams_r, {"period": 14}),
    "STOCHASTIC": (stochastic, {"period": 14, "smooth": 3, "component": "k"}),
    "HISTORICAL_VOLATILITY": (historical_volatility, {"period": 20}),
    "PARKINSON_VOLATILITY": (parkinson_volatility, {"period": 20}),
    "RELATIVE_STRENGTH": (relative_strength, {"period": 55}), "ADX": (adx, {"period": 14}),
    "RS_20": (relative_strength, {"period": 20}), "RS_55": (relative_strength, {"period": 55}),
}

DESCRIPTIONS = {
    "SMA": "Trailing simple average of closing prices.",
    "EMA": "Trailing exponentially weighted average of closing prices.",
    "WMA": "Trailing linearly weighted average of closing prices.",
    "RSI": "Wilder relative strength index on closing-price changes.",
    "MACD": "Difference between fast and slow EMAs, signal, or histogram.",
    "ATR": "Wilder average true range, including prior-close gaps.",
    "BOLLINGER": "Rolling mean plus or minus a standard-deviation band.",
    "KELTNER": "EMA channel offset by ATR.",
    "SUPERTREND": "ATR-based trailing trend band and direction.",
    "ICHIMOKU": "Conversion, base, or cloud line; cloud values are shifted causally.",
    "ROC": "Percent change in close over the configured lookback.",
    "MOMENTUM": "Difference between the current close and close N observations earlier.",
    "VOLUME_SMA": "Trailing average of daily volume.",
    "VWAP": "Rolling daily-bar VWAP proxy, not intraday session VWAP.",
    "OBV": "Cumulative volume signed by close-to-close direction.",
    "MFI": "Money flow index derived from typical price and volume.",
    "CMF": "Chaikin money flow over a trailing window.",
    "ACCUMULATION_DISTRIBUTION": "Cumulative close-location value multiplied by volume.",
    "CCI": "Commodity channel index of typical price.",
    "WILLIAMS_R": "Williams percent range over a trailing high-low window.",
    "STOCHASTIC": "Stochastic oscillator percent K or its smoothed percent D.",
    "STOCHASTIC_RSI": "Stochastic normalization of RSI with configurable K and D smoothing.",
    "HISTORICAL_VOLATILITY": "Annualized standard deviation of log returns.",
    "PARKINSON_VOLATILITY": "Annualized high-low range volatility estimator.",
    "RELATIVE_STRENGTH": "Stock total-price change relative to a benchmark over a lookback.",
    "RS_20": "20-session stock return relative to the benchmark return.",
    "RS_55": "55-session stock return relative to the benchmark return.",
    "ADX": "Wilder average directional index.",
}


def required_lookback(name: str, params: dict) -> int:
    if name == "MACD":
        return _period(params, "slow", 26) + _period(params, "signal", 9) - 1
    if name == "ICHIMOKU":
        component = params.get("component", "conversion")
        displacement = _period(params, "displacement", 26)
        conversion = _period(params, "conversion", 9)
        base = _period(params, "base", 26)
        if component == "span_a":
            return max(conversion, base) + displacement
        if component == "span_b":
            return _period(params, "span_b", 52) + displacement
        return conversion if component == "conversion" else base
    if name == "KELTNER":
        return max(_period(params, "period", 20), _period(params, "atr_period", 10) + 1)
    if name == "SUPERTREND":
        return _period(params, "period", 10) + 1
    if name == "ADX":
        return 2 * _period(params, default=14)
    if name in {"RSI", "ROC", "HISTORICAL_VOLATILITY", "RELATIVE_STRENGTH", "RS_20", "RS_55", "MFI"}:
        return _period(params, default={"RSI": 14, "ROC": 12, "HISTORICAL_VOLATILITY": 20,
                                        "RELATIVE_STRENGTH": 55, "RS_20": 20, "RS_55": 55, "MFI": 14}[name]) + 1
    if name == "STOCHASTIC":
        return _period(params, "period", 14) + (
            _period(params, "smooth", 3) - 1 if params.get("component", "k") == "d" else 0
        )
    if name == "STOCHASTIC_RSI":
        return (
            _period(params, "rsi_period", 14)
            + _period(params, "stoch_period", 14)
            + _period(params, "smooth_k", 3) - 1
            + (_period(params, "smooth_d", 3) - 1 if params.get("component", "k") == "d" else 0)
        )
    if "period" in params:
        return _period(params, default=20)
    return 1


class IndicatorEngine:
    """Calculate indicator values from data available at each row's date."""

    @staticmethod
    def definitions() -> list[dict]:
        return [
            {
                "name": name,
                "description": DESCRIPTIONS[name],
                "default_parameters": params,
                "required_lookback": required_lookback(name, params),
            }
            for name, (_, params) in sorted(INDICATORS.items())
        ]

    def calculate(
        self, frame: pd.DataFrame, name: str, parameters: dict | None = None,
        benchmark_close: pd.Series | None = None,
    ) -> pd.Series:
        key = name.strip().upper()
        if key not in INDICATORS:
            raise ValueError(f"Unsupported indicator: {name}")
        unknown = set(parameters or {}) - set(INDICATORS[key][1])
        if unknown:
            raise ValueError(f"Unsupported {key} parameters: {', '.join(sorted(unknown))}")
        data = _columns(frame)
        if not data.index.is_monotonic_increasing or not data.index.is_unique:
            raise ValueError("Price index must be unique and sorted in ascending time order")
        return INDICATORS[key][0](data, {**INDICATORS[key][1], **(parameters or {})}, benchmark_close).rename(key)
