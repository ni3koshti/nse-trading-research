"""Shared, causal daily-OHLCV indicators.

Seeds, warm-ups and edge behavior are recorded in ``INDICATOR_SPECS``.
All windows are trailing. Invalid bars produce NaN indicator values and break
the calculation segment; zero volume remains valid input.
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def _spec(inputs, first, warmup, *, volume=False, formula):
    return {
        "inputs": tuple(inputs),
        "first_valid_index": first,
        "warmup": warmup,
        "volume_required": volume,
        "session_required": True,
        "serialize": True,
        "formula": formula,
        "seed": "Full trailing window required.",
        "edge_behavior": "Insufficient history or an invalid bar in the segment yields NaN.",
    }


INDICATOR_SPECS = {
    "EMA10": _spec(("Close",), 0, 10, formula="EWM span=10, adjust=False; seeded at the first close."),
    "EMA12": _spec(("Close",), 0, 12, formula="EWM span=12, adjust=False; seeded at the first close."),
    "EMA20": _spec(("Close",), 0, 20, formula="EWM span=20, adjust=False; seeded at the first close."),
    "EMA21": _spec(("Close",), 0, 21, formula="EWM span=21, adjust=False; seeded at the first close."),
    "EMA26": _spec(("Close",), 0, 26, formula="EWM span=26, adjust=False; seeded at the first close."),
    "EMA50": _spec(("Close",), 0, 50, formula="EWM span=50, adjust=False; seeded at the first close."),
    "EMA100": _spec(("Close",), 0, 100, formula="EWM span=100, adjust=False; seeded at the first close."),
    "EMA200": _spec(("Close",), 0, 200, formula="EWM span=200, adjust=False; seeded at the first close."),
    "SMA20": _spec(("Close",), 19, 20, formula="Trailing 20-close arithmetic mean; full window required."),
    "SMA50": _spec(("Close",), 49, 50, formula="Trailing 50-close arithmetic mean; full window required."),
    "SMA100": _spec(("Close",), 99, 100, formula="Trailing 100-close arithmetic mean; full window required."),
    "SMA200": _spec(("Close",), 199, 200, formula="Trailing 200-close arithmetic mean; full window required."),
    "RSI14": _spec(("Close",), 14, 15, formula="Wilder alpha=1/14 EWM of gains/losses; first delta is NaN."),
    "RSI": _spec(("Close",), 14, 15, formula="Legacy alias of RSI14."),
    "MACD": _spec(("Close",), 0, 34, formula="EWM(12)-EWM(26), both adjust=False; scanner warm-up 34."),
    "MACD_SIGNAL": _spec(("Close",), 0, 34, formula="EWM(9) of MACD, adjust=False; scanner warm-up 34."),
    "ATR14": _spec(("High", "Low", "Close"), 13, 14,
                   formula="TR; first ATR is mean of first 14 TR values, then Wilder recurrence."),
    "RELATIVE_VOLUME": _spec(("Volume",), 20, 21, volume=True,
                             formula="Current volume / previous 20-volume mean; denominator zero gives NaN."),
    "REL_VOLUME": _spec(("Volume",), 20, 21, volume=True, formula="Legacy alias of RELATIVE_VOLUME."),
    "AVG_VOLUME_PREVIOUS": _spec(("Volume",), 20, 21, volume=True,
                                 formula="Mean of previous 20 volumes; current bar excluded."),
    "AVG_VOLUME_20": _spec(("Volume",), 20, 21, volume=True,
                           formula="Legacy alias of AVG_VOLUME_PREVIOUS."),
    "PLUS_DI14": _spec(("High", "Low", "Close"), 13, 14,
                       formula="100 * Wilder-smoothed +DM / Wilder-smoothed TR."),
    "MINUS_DI14": _spec(("High", "Low", "Close"), 13, 14,
                        formula="100 * Wilder-smoothed -DM / Wilder-smoothed TR."),
    "ADX14": _spec(("High", "Low", "Close"), 26, 27,
                   formula="Wilder-smoothed DX; first ADX is mean of the first 14 valid DX values."),
    "SUPERTREND10_3": _spec(("High", "Low", "Close"), 9, 10,
                            formula="Basic bands are midpoint +/- 3*ATR; final bands ratchet unless prior close resets them; trend switches on close crossing the prior opposite band."),
    "SUPERTREND_DIRECTION10_3": _spec(("High", "Low", "Close"), 9, 10,
                                      formula="1 bullish, -1 bearish; switches only across the prior final opposite band."),
    "BB_MID20": _spec(("Close",), 19, 20, formula="20-close SMA; full window required."),
    "BB_UPPER20_2": _spec(("Close",), 19, 20,
                          formula="BB_MID20 + 2*population standard deviation (ddof=0)."),
    "BB_LOWER20_2": _spec(("Close",), 19, 20,
                          formula="BB_MID20 - 2*population standard deviation (ddof=0)."),
    "BB_PCT_B20": _spec(("Close",), 19, 20,
                        formula="(Close - lower band)/(upper band - lower band); zero width gives NaN."),
    "STOCH_K14": _spec(("High", "Low", "Close"), 13, 14,
                       formula="100*(Close-lowest low14)/(highest high14-lowest low14); zero range gives NaN."),
    "STOCH_D14_3": _spec(("High", "Low", "Close"), 15, 16,
                         formula="Three-period SMA of STOCH_K14; full window required."),
    "CMF20": _spec(("High", "Low", "Close", "Volume"), 19, 20, volume=True,
                   formula="20-bar money-flow-volume sum / volume sum; zero range multiplier=0; zero denominator gives NaN."),
    "OBV": _spec(("Close", "Volume"), 0, 2, volume=True,
                 formula="Seed 0; add/subtract current volume by close direction; zero volume leaves OBV unchanged."),
}

for _field, _indicator in INDICATOR_SPECS.items():
    _indicator["output_name"] = _field
    if _field.startswith("EMA"):
        _indicator["seed"] = "First close of each contiguous valid segment; adjust=False recursive EWM."
    elif _field.startswith(("RSI", "RELATIVE_VOLUME", "REL_VOLUME", "AVG_VOLUME")):
        _indicator["seed"] = "First value follows the named EWM or prior-window formula; no prior segment state."
    elif _field in {"MACD", "MACD_SIGNAL"}:
        _indicator["seed"] = "Fast/slow EWMs seed from first close; signal EWM seeds from first MACD."
    elif _field == "ATR14":
        _indicator["seed"] = "Arithmetic mean of the first 14 true ranges; then Wilder recurrence."
    elif _field in {"PLUS_DI14", "MINUS_DI14"}:
        _indicator["seed"] = "First 14 true-range and directional-movement samples use arithmetic means."
    elif _field == "ADX14":
        _indicator["seed"] = "Arithmetic mean of the first 14 valid DX values after Wilder DI smoothing."
    elif _field.startswith("SUPERTREND"):
        _indicator["seed"] = "First ATR10-valid bar; bullish if close is at/above midpoint, else bearish."
    elif _field == "OBV":
        _indicator["seed"] = "Zero at the first bar of each contiguous valid segment."
    _indicator["edge_behavior"] = (
        "Invalid/non-finite OHLCV breaks the segment; no state is carried across gaps; "
        "zero denominators yield NaN where division is required."
    )
for _field in ("RELATIVE_VOLUME", "REL_VOLUME"):
    INDICATOR_SPECS[_field]["edge_behavior"] += (
        " Legacy strategy mode retains the prior infinity result when current volume is "
        "positive and the prior-volume average is zero."
    )

INDICATOR_FIELDS = frozenset(INDICATOR_SPECS)
OHLCV_FIELDS = ("Open", "High", "Low", "Close", "Volume")


def _truth(value: Any) -> bool:
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    return str(value).strip().lower() in {"true", "1", "yes"}


def _ohlcv_values(frame: pd.DataFrame) -> np.ndarray:
    columns = frame.loc[:, OHLCV_FIELDS]
    try:
        return columns.apply(pd.to_numeric, errors="coerce").to_numpy(
            dtype=float, na_value=np.nan)
    except (OverflowError, TypeError, ValueError):
        values = np.full(columns.shape, np.nan, dtype=float)
        for column_index, field in enumerate(OHLCV_FIELDS):
            for row_index, value in enumerate(columns[field].to_numpy()):
                try:
                    values[row_index, column_index] = float(value)
                except (TypeError, ValueError, OverflowError):
                    continue
        return values


def _valid_bars(frame: pd.DataFrame) -> np.ndarray:
    values = _ohlcv_values(frame)
    finite = np.isfinite(values).all(axis=1)
    open_, high, low, close, volume = values.T
    valid = (finite & (open_ > 0) & (high > 0) & (low > 0) & (close > 0) &
             (volume >= 0) & (high >= np.maximum(open_, close)) &
             (low <= np.minimum(open_, close)) & (high >= low))
    if "valid_price_observation" in frame:
        valid &= frame.valid_price_observation.map(_truth).to_numpy(dtype=bool)
    return valid


def _segments(valid: np.ndarray):
    indices = np.flatnonzero(valid)
    if not len(indices):
        return
    breaks = np.flatnonzero(np.diff(indices) > 1) + 1
    for group in np.split(indices, breaks):
        if len(group):
            yield int(group[0]), int(group[-1]) + 1


def _wilder(values: np.ndarray, period: int) -> np.ndarray:
    result = np.full(len(values), np.nan, dtype=float)
    count = 0
    total = 0.0
    previous = np.nan
    for i, value in enumerate(values):
        if not np.isfinite(value):
            count = 0
            total = 0.0
            previous = np.nan
            continue
        if count < period:
            total += value
            count += 1
            if count == period:
                previous = total / period
                result[i] = previous
        else:
            previous = (previous * (period - 1) + value) / period
            result[i] = previous
    return result


def _true_range(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> np.ndarray:
    previous_close = np.roll(close, 1)
    previous_close[0] = np.nan
    return np.fmax.reduce([
        high - low,
        np.abs(high - previous_close),
        np.abs(low - previous_close),
    ])


def _adx(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 14):
    tr = _true_range(high, low, close)
    up = np.diff(high, prepend=np.nan)
    down = -np.diff(low, prepend=np.nan)
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    plus_dm[0] = 0.0
    minus_dm[0] = 0.0
    smoothed_tr = _wilder(tr, period)
    smoothed_plus = _wilder(plus_dm, period)
    smoothed_minus = _wilder(minus_dm, period)
    plus_di = np.divide(100.0 * smoothed_plus, smoothed_tr,
                        out=np.full(len(close), np.nan), where=smoothed_tr != 0)
    minus_di = np.divide(100.0 * smoothed_minus, smoothed_tr,
                         out=np.full(len(close), np.nan), where=smoothed_tr != 0)
    di_sum = plus_di + minus_di
    dx = np.full(len(close), np.nan)
    finite_di = np.isfinite(plus_di) & np.isfinite(minus_di)
    zero_di_sum = finite_di & (di_sum == 0)
    dx[zero_di_sum] = 0.0
    np.divide(100.0 * np.abs(plus_di - minus_di), di_sum,
              out=dx, where=finite_di & (di_sum != 0))
    return plus_di, minus_di, _wilder(dx, period)


def _supertrend(high: np.ndarray, low: np.ndarray, close: np.ndarray,
                atr_period: int = 10, multiplier: float = 3.0):
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        tr = _true_range(high, low, close)
        atr = _wilder(tr, atr_period)
        midpoint = high / 2.0 + low / 2.0
        basic_upper = midpoint + multiplier * atr
        basic_lower = midpoint - multiplier * atr
    upper = np.full(len(close), np.nan)
    lower = np.full(len(close), np.nan)
    trend = np.full(len(close), np.nan)
    direction = np.full(len(close), np.nan)
    for i in range(len(close)):
        if not np.isfinite([atr[i], midpoint[i], basic_upper[i], basic_lower[i]]).all():
            continue
        previous_state = [upper[i - 1], lower[i - 1], direction[i - 1]] if i else []
        if not previous_state or not np.isfinite(previous_state).all():
            upper[i] = basic_upper[i]
            lower[i] = basic_lower[i]
            direction[i] = 1.0 if close[i] >= midpoint[i] else -1.0
            trend[i] = lower[i] if direction[i] > 0 else upper[i]
            continue
        upper[i] = (basic_upper[i] if
                    basic_upper[i] < upper[i - 1] or close[i - 1] > upper[i - 1]
                    else upper[i - 1])
        lower[i] = (basic_lower[i] if
                    basic_lower[i] > lower[i - 1] or close[i - 1] < lower[i - 1]
                    else lower[i - 1])
        if direction[i - 1] > 0:
            direction[i] = -1.0 if close[i] < lower[i - 1] else 1.0
        else:
            direction[i] = 1.0 if close[i] > upper[i - 1] else -1.0
        trend[i] = lower[i] if direction[i] > 0 else upper[i]
    return trend, direction


def _calculate_segment(frame: pd.DataFrame, start: int, stop: int, outputs: dict[str, np.ndarray],
                       *, ema_fast_period: int, ema_slow_period: int, rsi_period: int,
                       macd_fast_period: int, macd_slow_period: int,
                       macd_signal_period: int, atr_period: int,
                       relative_volume_period: int,
                       legacy_relative_volume_zero_denominator: bool) -> None:
    positions = np.arange(start, stop)
    segment = frame.iloc[start:stop]
    close = pd.to_numeric(segment.Close, errors="coerce").to_numpy(dtype=float)
    high = pd.to_numeric(segment.High, errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(segment.Low, errors="coerce").to_numpy(dtype=float)
    volume = pd.to_numeric(segment.Volume, errors="coerce").to_numpy(dtype=float)
    close_series = pd.Series(close)
    high_series = pd.Series(high)
    low_series = pd.Series(low)
    volume_series = pd.Series(volume)

    def store(name, values, *, allow_legacy_relative_volume_infinity=False):
        array = np.asarray(values, dtype=float)
        permitted_infinity = np.zeros(len(array), dtype=bool)
        if allow_legacy_relative_volume_infinity:
            permitted_infinity = (np.isposinf(array) & (volume > 0) &
                                  (average_previous_volume.to_numpy() == 0))
        outputs[name][positions] = np.where(
            np.isfinite(array) | permitted_infinity, array, np.nan)

    ema_periods = {
        "EMA10": 10, "EMA12": 12, "EMA20": ema_fast_period,
        "EMA21": 21, "EMA26": 26, "EMA50": ema_slow_period,
        "EMA100": 100, "EMA200": 200,
    }
    for name, period in ema_periods.items():
        store(name, close_series.ewm(span=period, adjust=False).mean().to_numpy())
    for period in (20, 50, 100, 200):
        store(f"SMA{period}", close_series.rolling(period, min_periods=period).mean().to_numpy())

    delta = close_series.diff()
    average_gain = delta.clip(lower=0).ewm(alpha=1 / rsi_period, adjust=False,
                                            min_periods=rsi_period).mean()
    average_loss = (-delta.clip(upper=0)).ewm(alpha=1 / rsi_period, adjust=False,
                                               min_periods=rsi_period).mean()
    relative_strength = average_gain / average_loss
    rsi = 100.0 - 100.0 / (1.0 + relative_strength)
    rsi.loc[(average_loss == 0) & (average_gain > 0)] = 100.0
    rsi.loc[(average_gain == 0) & (average_loss > 0)] = 0.0
    store("RSI14", rsi.to_numpy())
    store("RSI", rsi.to_numpy())

    macd_fast = close_series.ewm(span=macd_fast_period, adjust=False).mean()
    macd_slow = close_series.ewm(span=macd_slow_period, adjust=False).mean()
    macd = macd_fast - macd_slow
    macd_signal = macd.ewm(span=macd_signal_period, adjust=False).mean()
    store("MACD", macd.to_numpy())
    store("MACD_SIGNAL", macd_signal.to_numpy())

    average_previous_volume = volume_series.shift(1).rolling(
        relative_volume_period, min_periods=relative_volume_period).mean()
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        relative_volume = volume_series / average_previous_volume
    if not legacy_relative_volume_zero_denominator:
        relative_volume = relative_volume.where(average_previous_volume != 0)
    store("AVG_VOLUME_PREVIOUS", average_previous_volume.to_numpy())
    store("AVG_VOLUME_20", average_previous_volume.to_numpy())
    store("RELATIVE_VOLUME", relative_volume.to_numpy(),
          allow_legacy_relative_volume_infinity=legacy_relative_volume_zero_denominator)
    store("REL_VOLUME", relative_volume.to_numpy(),
          allow_legacy_relative_volume_infinity=legacy_relative_volume_zero_denominator)

    tr = _true_range(high, low, close)
    atr = _wilder(tr, atr_period)
    store("ATR14", atr)

    plus_di, minus_di, adx = _adx(high, low, close)
    store("PLUS_DI14", plus_di)
    store("MINUS_DI14", minus_di)
    store("ADX14", adx)

    supertrend, supertrend_direction = _supertrend(high, low, close)
    store("SUPERTREND10_3", supertrend)
    store("SUPERTREND_DIRECTION10_3", supertrend_direction)

    bb_mid = close_series.rolling(20, min_periods=20).mean()
    bb_std = close_series.rolling(20, min_periods=20).std(ddof=0)
    bb_upper = bb_mid + 2.0 * bb_std
    bb_lower = bb_mid - 2.0 * bb_std
    bb_width = bb_upper - bb_lower
    bb_pct = (close_series - bb_lower) / bb_width
    store("BB_MID20", bb_mid.to_numpy())
    store("BB_UPPER20_2", bb_upper.to_numpy())
    store("BB_LOWER20_2", bb_lower.to_numpy())
    store("BB_PCT_B20", bb_pct.to_numpy())

    lowest = low_series.rolling(14, min_periods=14).min()
    highest = high_series.rolling(14, min_periods=14).max()
    stoch_range = highest - lowest
    stoch_k = 100.0 * (close_series - lowest) / stoch_range
    stoch_d = stoch_k.rolling(3, min_periods=3).mean()
    store("STOCH_K14", stoch_k.to_numpy())
    store("STOCH_D14_3", stoch_d.to_numpy())

    price_range = high_series - low_series
    multiplier = ((close_series - low_series) - (high_series - close_series)) / price_range
    multiplier = multiplier.where(price_range != 0, 0.0)
    money_flow_volume = multiplier * volume_series
    volume_sum = volume_series.rolling(20, min_periods=20).sum()
    cmf = (money_flow_volume.rolling(20, min_periods=20).sum() / volume_sum).where(volume_sum != 0)
    store("CMF20", cmf.to_numpy())

    direction = np.sign(np.diff(close, prepend=close[0]))
    obv = np.cumsum(direction * volume)
    obv[0] = 0.0
    store("OBV", obv)


def calculate_indicators(
    df: pd.DataFrame,
    *,
    ema_fast_period: int = 20,
    ema_slow_period: int = 50,
    rsi_period: int = 14,
    macd_fast_period: int = 12,
    macd_slow_period: int = 26,
    macd_signal_period: int = 9,
    atr_period: int = 14,
    relative_volume_period: int = 20,
    sort_by_date: bool = False,
    legacy_relative_volume_zero_denominator: bool = False,
) -> pd.DataFrame:
    """Return a copy with shared legacy and expanded indicator columns.

    Rows with non-finite OHLCV, invalid OHLC relationships, negative volume, or
    a false ``valid_price_observation`` flag are marked invalid. They receive
    NaN indicators and split the calculation into independent contiguous runs.
    ``legacy_relative_volume_zero_denominator`` is an explicit opt-in for
    in-memory historical reproduction; production strategy and scanner paths
    use the strict default.
    """
    missing = sorted(set(OHLCV_FIELDS) - set(df.columns))
    if missing:
        raise ValueError(f"OHLCV history is missing required columns: {', '.join(missing)}")
    periods = (ema_fast_period, ema_slow_period, rsi_period, macd_fast_period,
               macd_slow_period, macd_signal_period, atr_period, relative_volume_period)
    if any(not isinstance(period, int) or isinstance(period, bool) or period < 1 for period in periods):
        raise ValueError("Indicator periods must be positive integers")
    frame = df.copy()
    if sort_by_date:
        if "Date" not in frame:
            raise ValueError("Date is required when sort_by_date=True")
        frame = frame.sort_values("Date").reset_index(drop=True)
    outputs = {field: np.full(len(frame), np.nan, dtype=float) for field in INDICATOR_SPECS}
    valid = _valid_bars(frame)
    for start, stop in _segments(valid):
        with np.errstate(over="ignore", divide="ignore", invalid="ignore", under="ignore"):
            _calculate_segment(
                frame, start, stop, outputs,
                ema_fast_period=ema_fast_period,
                ema_slow_period=ema_slow_period,
                rsi_period=rsi_period,
                macd_fast_period=macd_fast_period,
                macd_slow_period=macd_slow_period,
                macd_signal_period=macd_signal_period,
                atr_period=atr_period,
                relative_volume_period=relative_volume_period,
                legacy_relative_volume_zero_denominator=legacy_relative_volume_zero_denominator,
            )
    for field, values in outputs.items():
        frame[field] = values
    return frame
