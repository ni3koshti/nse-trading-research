
from pathlib import Path
import time

import pandas as pd
import yfinance as yf


BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
HISTORY_DIR = DATA_DIR / "history"

UNIVERSE_FILE = DATA_DIR / "nifty500_universe.csv"
REPORT_FILE = DATA_DIR / "download_report.csv"

PERIOD = "5y"
INTERVAL = "1d"
BATCH_SIZE = 40


def extract_stock_data(raw, symbol):

    if raw.empty:
        return pd.DataFrame()

    if isinstance(raw.columns, pd.MultiIndex):

        for level in range(raw.columns.nlevels):
            if symbol in raw.columns.get_level_values(level):
                stock = raw.xs(
                    symbol,
                    axis=1,
                    level=level
                )
                return stock

        return pd.DataFrame()

    return raw.copy()


def download_batch(symbols):

    return yf.download(
        tickers=symbols,
        period=PERIOD,
        interval=INTERVAL,
        auto_adjust=True,
        group_by="ticker",
        progress=False,
        threads=True,
        timeout=30
    )


def main():

    if not UNIVERSE_FILE.exists():
        raise FileNotFoundError(
            "Nifty 500 universe not found. Run universe.py first."
        )

    HISTORY_DIR.mkdir(parents=True, exist_ok=True)

    universe = pd.read_csv(UNIVERSE_FILE)

    symbols = (
        universe["Yahoo Symbol"]
        .dropna()
        .astype(str)
        .unique()
        .tolist()
    )

    print(f"\nNIFTY 500 DATA DOWNLOAD")
    print("-----------------------")
    print(f"Stocks: {len(symbols)}")
    print(f"Period: {PERIOD}")
    print(f"Batch size: {BATCH_SIZE}")

    report = []

    batches = [
        symbols[i:i + BATCH_SIZE]
        for i in range(0, len(symbols), BATCH_SIZE)
    ]

    for batch_number, batch in enumerate(batches, start=1):

        print(
            f"\nDownloading batch {batch_number}/{len(batches)} "
            f"({len(batch)} stocks)"
        )

        try:
            raw = download_batch(batch)

        except Exception as error:

            print(f"Batch error: {error}")

            for symbol in batch:
                report.append({
                    "Symbol": symbol,
                    "Status": "BATCH_FAILED",
                    "Rows": 0,
                    "First Date": None,
                    "Last Date": None,
                    "Error": str(error)
                })

            time.sleep(2)
            continue

        for symbol in batch:

            try:
                df = extract_stock_data(raw, symbol)

                if df.empty:
                    raise ValueError("No Yahoo Finance data")

                df = df.dropna(subset=["Close"])

                if df.empty:
                    raise ValueError("No valid closing prices")

                df = df.sort_index()
                df.index.name = "Date"

                output_file = HISTORY_DIR / f"{symbol}.csv"
                df.to_csv(output_file)

                report.append({
                    "Symbol": symbol,
                    "Status": "SUCCESS",
                    "Rows": len(df),
                    "First Date": str(df.index.min().date()),
                    "Last Date": str(df.index.max().date()),
                    "Error": ""
                })

                print(f"  OK  {symbol}: {len(df)} rows")

            except Exception as error:

                report.append({
                    "Symbol": symbol,
                    "Status": "FAILED",
                    "Rows": 0,
                    "First Date": None,
                    "Last Date": None,
                    "Error": str(error)
                })

                print(f"  FAIL {symbol}: {error}")

        time.sleep(1)

    report_df = pd.DataFrame(report)
    report_df.to_csv(REPORT_FILE, index=False)

    successful = (report_df["Status"] == "SUCCESS").sum()
    failed = len(report_df) - successful

    print("\n========== DOWNLOAD SUMMARY ==========")
    print(f"Total stocks: {len(symbols)}")
    print(f"Successful: {successful}")
    print(f"Failed: {failed}")
    print(f"Report: {REPORT_FILE}")
    print(f"History folder: {HISTORY_DIR}")


if __name__ == "__main__":
    main()
