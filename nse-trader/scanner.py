
import yfinance as yf
import pandas as pd

from config import STOCKS
from indicators import calculate_indicators


def scan_stock(symbol):

    try:
        df = yf.download(
            symbol,
            period="6mo",
            interval="1d",
            auto_adjust=True,
            progress=False
        )

        if df.empty or len(df) < 60:
            print(f"Insufficient data: {symbol}")
            return None

        # Handle possible multi-level Yahoo columns
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)

        df = calculate_indicators(df)

        latest = df.iloc[-1]

        conditions = {
            "Above EMA20": latest["Close"] > latest["EMA20"],
            "Above EMA50": latest["Close"] > latest["EMA50"],
            "RSI > 55": latest["RSI"] > 55,
            "Relative Volume > 1.5": latest["REL_VOLUME"] > 1.5,
            "MACD Bullish": latest["MACD"] > latest["MACD_SIGNAL"],
        }

        score = 0

        if latest["Close"] > latest["EMA20"]:
            score += 15

        if latest["Close"] > latest["EMA50"]:
            score += 15

        if latest["EMA20"] > latest["EMA50"]:
            score += 10

        if latest["RSI"] > 55:
            score += 20

        if latest["REL_VOLUME"] > 1.5:
            score += 20

        if latest["MACD"] > latest["MACD_SIGNAL"]:
            score += 20

        if score >= 80:
            classification = "STRONG"
        elif score >= 60:
            classification = "DEVELOPING"
        else:
            classification = "WEAK"

        
        passed = all(conditions.values())

        failed_conditions = [
             name for name, passed_condition in conditions.items()
             if not passed_condition
        ]

        return {
            "Symbol": symbol,
            "Close": round(float(latest["Close"]), 2),
            "EMA20": round(float(latest["EMA20"]), 2),
            "EMA50": round(float(latest["EMA50"]), 2),
            "RSI": round(float(latest["RSI"]), 2),
            "Relative Volume": round(float(latest["REL_VOLUME"]), 2),
            "MACD": round(float(latest["MACD"]), 3),
            "Signal": "BUY WATCHLIST" if passed else "NOT QUALIFIED",
            "Conditions": conditions,
            "Failed Conditions": ", ".join(failed_conditions),
            "Score": score,
            "Classification": classification,
        }

    except Exception as e:
        print(f"Error scanning {symbol}: {e}")
        return None


def main():

    results = []

    print("\nStarting NSE stock scan...\n")

    for symbol in STOCKS:

        print(f"Scanning {symbol}")

        result = scan_stock(symbol)

        if result:
            results.append(result)

    if not results:
        print("No stock data retrieved.")
        return

    df = pd.DataFrame(results)

    print("\n========== SCAN RESULTS ==========\n")

    print(
        df.drop(columns=["Conditions"])
        .to_string(index=False)
    )

    df.to_csv("nse-trader/scan_results.csv", index=False)

    print("\nResults saved to nse-trader/scan_results.csv")


if __name__ == "__main__":
    main()
