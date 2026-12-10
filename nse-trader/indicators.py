
import pandas as pd


def calculate_indicators(df):
    """
    Calculate EMA20, EMA50, RSI14, MACD and relative volume.
    Expects columns: Close, Volume.
    """

    df = df.copy()

    # Exponential moving averages
    df["EMA20"] = df["Close"].ewm(
        span=20, adjust=False
    ).mean()

    df["EMA50"] = df["Close"].ewm(
        span=50, adjust=False
    ).mean()

    # RSI 14 (Wilder smoothing)
    delta = df["Close"].diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1/14, adjust=False, min_periods=14
    ).mean()

    avg_loss = loss.ewm(
        alpha=1/14, adjust=False, min_periods=14
    ).mean()

    rs = avg_gain / avg_loss
    df["RSI"] = 100 - (100 / (1 + rs))

    # MACD (12, 26, 9)
    ema12 = df["Close"].ewm(
        span=12, adjust=False
    ).mean()

    ema26 = df["Close"].ewm(
        span=26, adjust=False
    ).mean()

    df["MACD"] = ema12 - ema26

    df["MACD_SIGNAL"] = df["MACD"].ewm(
        span=9, adjust=False
    ).mean()

    # Relative volume
    df["AVG_VOLUME_20"] = (
        df["Volume"].shift(1).rolling(20).mean()
    )

    df["REL_VOLUME"] = (
        df["Volume"] / df["AVG_VOLUME_20"]
    )
        # ATR 14 - Average True Range using Wilder's smoothing

    previous_close = df["Close"].shift(1)

    true_range = pd.concat(
        [
            df["High"] - df["Low"],
            (df["High"] - previous_close).abs(),
            (df["Low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)

    atr = pd.Series(float("nan"), index=df.index)

    period = 14

    if len(df) >= period:
        # Initial ATR: simple average of first 14 True Range values
        atr.iloc[period - 1] = true_range.iloc[:period].mean()

        # Subsequent ATR values: Wilder's smoothing
        for i in range(period, len(df)):
            atr.iloc[i] = (
                atr.iloc[i - 1] * (period - 1)
                + true_range.iloc[i]
            ) / period

    df["ATR14"] = atr

    return df
