
from pathlib import Path
from datetime import datetime, time

import pandas as pd

from indicators import calculate_indicators


# --------------------------------------------------
# PATHS AND SETTINGS
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
HISTORY_DIR = DATA_DIR / "history"

UNIVERSE_FILE = DATA_DIR / "nifty500_universe.csv"

OUTPUT_FILE = BASE_DIR / "scan_results.csv"
TOP_30_FILE = BASE_DIR / "top_30.csv"
ERROR_FILE = BASE_DIR / "scan_errors.csv"

MIN_HISTORY_ROWS = 60
TOP_N = 30

# Avoid using today's incomplete daily candle.
# NSE closing time is 3:30 PM; use 3:45 PM as a buffer.
SAFE_SCAN_TIME = time(15, 45)


# --------------------------------------------------
# LOAD UNIVERSE
# --------------------------------------------------

def load_universe():
    universe = pd.read_csv(UNIVERSE_FILE)

    required_columns = ["Symbol"]

    for column in required_columns:
        if column not in universe.columns:
            raise ValueError(
                f"Missing column in universe file: {column}"
            )

    if "Yahoo Symbol" not in universe.columns:
        universe["Yahoo Symbol"] = (
            universe["Symbol"].astype(str) + ".NS"
        )

    if "Company Name" not in universe.columns:
        universe["Company Name"] = universe["Symbol"]

    if "Industry" not in universe.columns:
        universe["Industry"] = "Unknown"

    return universe.drop_duplicates(subset=["Yahoo Symbol"])


# --------------------------------------------------
# LOAD HISTORICAL DATA
# --------------------------------------------------

def load_stock_history(yahoo_symbol):
    file_path = HISTORY_DIR / f"{yahoo_symbol}.csv"

    if not file_path.exists():
        raise FileNotFoundError(f"Missing file: {file_path.name}")

    df = pd.read_csv(file_path)

    required_columns = [
        "Date", "Open", "High", "Low", "Close", "Volume"
    ]

    missing = [
        column for column in required_columns
        if column not in df.columns
    ]

    if missing:
        raise ValueError(f"Missing columns: {missing}")

    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")

    for column in ["Open", "High", "Low", "Close", "Volume"]:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.dropna(subset=["Date", "Close", "Volume"])
    df = df.sort_values("Date")
    df = df.drop_duplicates(subset=["Date"], keep="last")
    df = df.reset_index(drop=True)

    # Exclude today's candle if the market may still be open.
    now = datetime.now()

    if (
        not df.empty
        and df["Date"].iloc[-1].date() == now.date()
        and now.time() < SAFE_SCAN_TIME
    ):
        df = df[df["Date"].dt.date < now.date()].copy()

    if len(df) < MIN_HISTORY_ROWS:
        raise ValueError(
            f"Insufficient history: {len(df)} rows"
        )

    return df


# --------------------------------------------------
# CALCULATE SCORE
# --------------------------------------------------

def evaluate_stock(df):
    df = calculate_indicators(df)

    latest = df.iloc[-1]

    close = latest["Close"]
    ema20 = latest["EMA20"]
    ema50 = latest["EMA50"]
    rsi = latest["RSI"]
    rel_volume = latest["REL_VOLUME"]
    macd = latest["MACD"]
    macd_signal = latest["MACD_SIGNAL"]

    values = [
        close, ema20, ema50, rsi,
        rel_volume, macd, macd_signal
    ]

    if any(pd.isna(value) for value in values):
        raise ValueError("Latest technical indicators are incomplete")

    score = 0
    failed_conditions = []

    # Trend conditions
    if close > ema20:
        score += 15
    else:
        failed_conditions.append("Close below EMA20")

    if close > ema50:
        score += 15
    else:
        failed_conditions.append("Close below EMA50")

    if ema20 > ema50:
        score += 10
    else:
        failed_conditions.append("EMA20 below EMA50")

    # Momentum condition
    if rsi > 55:
        score += 20
    else:
        failed_conditions.append("RSI below 55")

    # Volume condition
    if rel_volume > 1.5:
        score += 20
    else:
        failed_conditions.append("Relative volume below 1.5")

    # MACD condition
    if macd > macd_signal:
        score += 20
    else:
        failed_conditions.append("MACD below signal")

    # Separate confirmation flags
    volume_confirmed = rel_volume > 1.5
    momentum_confirmed = rsi > 55 and macd > macd_signal

    # Core entry-screen conditions
    qualified = (
        close > ema20
        and close > ema50
        and ema20 > ema50
        and rsi > 55
        and rel_volume > 1.5
        and macd > macd_signal
    )

    if score >= 90:
        classification = "STRONG"
    elif score >= 70:
        classification = "DEVELOPING"
    else:
        classification = "WEAK"
    
    if rel_volume >= 5:
        volume_alert = "EXTREME"
    elif rel_volume >= 3:
        volume_alert = "HIGH"
    elif rel_volume >= 1.5:
        volume_alert = "ABOVE_AVERAGE"
    else:
        volume_alert = "NORMAL"

    return {
        "Date": latest["Date"].strftime("%Y-%m-%d"),
        "Close": round(close, 2),
        "EMA20": round(ema20, 2),
        "EMA50": round(ema50, 2),
        "RSI": round(rsi, 2),
        "RelVolume": round(rel_volume, 2),
        "MACD": round(macd, 2),
        "MACD_SIGNAL": round(macd_signal, 2),
        "Score": score,
        "Classification": classification,
        "VolumeConfirmed": volume_confirmed,
        "MomentumConfirmed": momentum_confirmed,
        "Signal": "QUALIFIED" if qualified else "NOT QUALIFIED",
        "FailedConditions": "; ".join(failed_conditions),
        "VolumeAlert": volume_alert,
    }

def load_market_status():
    file_path = HISTORY_DIR / "NIFTY50.csv"

    if not file_path.exists():
        raise FileNotFoundError("NIFTY50.csv not found. Download it first.")

    df = pd.read_csv(file_path)

    df["Date"] = pd.to_datetime(df["Date"], errors="coerce")

    for column in ["Open", "High", "Low", "Close", "Volume"]:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    df = df.dropna(subset=["Date", "Close"])
    df = df.sort_values("Date").reset_index(drop=True)

    # Exclude today's incomplete candle, if the market is still open.
    now = datetime.now()

    if (
        not df.empty
        and df["Date"].iloc[-1].date() == now.date()
        and now.time() < SAFE_SCAN_TIME
    ):
        df = df[df["Date"].dt.date < now.date()].copy()

    if len(df) < MIN_HISTORY_ROWS:
        raise ValueError("Insufficient Nifty 50 historical data")

    df = calculate_indicators(df)
    latest = df.iloc[-1]

    close = latest["Close"]
    ema20 = latest["EMA20"]
    ema50 = latest["EMA50"]

    if any(pd.isna(value) for value in [close, ema20, ema50]):
        raise ValueError("Nifty 50 indicators are incomplete")

    market_confirmed = (
        close > ema20
        and ema20 > ema50
    )

    return {
        "MarketDate": latest["Date"].strftime("%Y-%m-%d"),
        "MarketClose": round(close, 2),
        "MarketEMA20": round(ema20, 2),
        "MarketEMA50": round(ema50, 2),
        "MarketConfirmed": market_confirmed,
        "MarketStatus": (
            "BULLISH" if market_confirmed else "NOT CONFIRMED"
        ),
    }


# --------------------------------------------------
# MAIN SCANNER
# --------------------------------------------------

def main():
    print("\n======================================")
    print("       NIFTY 500 TECHNICAL SCANNER")
    print("======================================\n")

    universe = load_universe()
    market = load_market_status()

    print("\nNIFTY 50 MARKET STATUS")
    print("----------------------")
    print(f"Date: {market['MarketDate']}")
    print(f"Close: {market['MarketClose']}")
    print(f"EMA20: {market['MarketEMA20']}")
    print(f"EMA50: {market['MarketEMA50']}")
    print(f"Market trend: {market['MarketStatus']}")
    
    print(f"Stocks in universe: {len(universe)}")
    print("Reading local historical data...\n")

    results = []
    errors = []

    for index, stock in universe.iterrows():
        symbol = stock["Yahoo Symbol"]
        company = stock["Company Name"]
        industry = stock["Industry"]

        try:
            history = load_stock_history(symbol)
            metrics = evaluate_stock(history)

            results.append({
                "Symbol": stock["Symbol"],
                "Company": company,
                "Industry": industry,
                **metrics,
            })

        except Exception as error:
            errors.append({
                "Symbol": stock["Symbol"],
                "Yahoo Symbol": symbol,
                "Error": str(error),
            })

        processed = len(results) + len(errors)

        if processed % 50 == 0:
            print(f"Processed {processed}/{len(universe)} stocks")

    if not results:
        print("\nNo stocks were successfully scanned.")
        return

    result_df = pd.DataFrame(results)

    result_df = result_df.sort_values(
        by=["Score", "RelVolume"],
        ascending=[False, False],
    ).reset_index(drop=True)

    # Attach Nifty 50 market status to every stock
    for column, value in market.items():
        result_df[column] = value

    # Stocks passing both stock and market filters
    market_confirmed_df = result_df[
        (result_df["Signal"] == "QUALIFIED")
     & (result_df["MarketConfirmed"] == True)
    ].copy()

    market_watchlist_file = BASE_DIR / "market_confirmed_watchlist.csv"

    market_confirmed_df.to_csv(
        market_watchlist_file,
        index=False,
)
    print(f"Market status:        {market['MarketStatus']}")
    print(f"Market-confirmed:     {len(market_confirmed_df)}")
    print(f"Market watchlist:     {market_watchlist_file}")

    result_df.to_csv(OUTPUT_FILE, index=False)

    result_df.head(TOP_N).to_csv(
        TOP_30_FILE,
        index=False,
    )
    qualified_df = result_df[
    result_df["Signal"] == "QUALIFIED"
    ].copy()

    qualified_file = BASE_DIR / "qualified_watchlist.csv"

    qualified_df.to_csv(qualified_file, index=False)

    print(f"Qualified watchlist: {qualified_file}")

    if errors:
        pd.DataFrame(errors).to_csv(ERROR_FILE, index=False)

    qualified_count = (
        result_df["Signal"] == "QUALIFIED"
    ).sum()

    strong_count = (
        result_df["Classification"] == "STRONG"
    ).sum()

    volume_count = result_df["VolumeConfirmed"].sum()

    print("\n======================================")
    print("             SCAN SUMMARY")
    print("======================================")

    print(f"Universe stocks:       {len(universe)}")
    print(f"Successfully scanned:  {len(results)}")
    print(f"Failed:                {len(errors)}")
    print(f"Strong classification: {strong_count}")
    print(f"Volume confirmed:      {volume_count}")
    print(f"Qualified signals:     {qualified_count}")

    print("\nTOP 30 STOCKS")
    print("--------------------------------------")

    display_columns = [
        "Symbol",
        "Close",
        "RSI",
        "RelVolume",
        "Score",
        "Classification",
        "Signal",
        "VolumeAlert",
    ]

    print(
        result_df[display_columns]
        .head(TOP_N)
        .to_string(index=False)
    )

    print("\nOutput files:")
    print(f"Full results: {OUTPUT_FILE}")
    print(f"Top 30:       {TOP_30_FILE}")

    if errors:
        print(f"Error report: {ERROR_FILE}")

    print("\nScanner completed.")


if __name__ == "__main__":
    main()
