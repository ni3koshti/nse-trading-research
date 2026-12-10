
from pathlib import Path
import yfinance as yf
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "data" / "history"
OUTPUT_FILE = OUTPUT_DIR / "NIFTY50.csv"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

print("Downloading Nifty 50 historical data...")

df = yf.download(
    "^NSEI",
    period="5y",
    interval="1d",
    auto_adjust=True,
    progress=False,
)

if df.empty:
    raise RuntimeError("Nifty 50 download returned no data")

# Handle Yahoo Finance MultiIndex columns
if isinstance(df.columns, pd.MultiIndex):
    df.columns = df.columns.get_level_values(0)

df = df.reset_index()

# Keep the standard OHLCV format
df = df[["Date", "Open", "High", "Low", "Close", "Volume"]]

df.to_csv(OUTPUT_FILE, index=False)

print("\nNifty 50 data downloaded successfully")
print(f"Rows: {len(df)}")
print(f"Latest date: {df['Date'].iloc[-1]}")
print(f"Saved to: {OUTPUT_FILE}")
