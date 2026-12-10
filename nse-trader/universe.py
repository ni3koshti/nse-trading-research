
from pathlib import Path
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"

INPUT_FILE = DATA_DIR / "nifty500_constituents.csv"
OUTPUT_FILE = DATA_DIR / "nifty500_universe.csv"


def load_nifty500():

    if not INPUT_FILE.exists():
        raise FileNotFoundError(
            f"Constituent file not found: {INPUT_FILE}"
        )

    df = pd.read_csv(INPUT_FILE)

    required_columns = [
        "Company Name",
        "Industry",
        "Symbol",
        "Series",
        "ISIN Code",
    ]

    missing = set(required_columns) - set(df.columns)

    if missing:
        raise ValueError(
            f"Missing CSV columns: {missing}"
        )

    df = df[required_columns].copy()

    # Clean symbols and series
    df["Symbol"] = df["Symbol"].astype(str).str.strip().str.upper()
    df["Series"] = df["Series"].astype(str).str.strip().str.upper()

    df = df.dropna(subset=["Symbol"])
    df = df[df["Symbol"] != ""]

    # Keep only regular equity series for initial swing scanner
    df = df[df["Series"] == "EQ"].copy()

    # Create Yahoo Finance symbols
    df["Yahoo Symbol"] = df["Symbol"] + ".NS"

    df = df.drop_duplicates(subset=["Symbol"])

    df = df.sort_values("Symbol").reset_index(drop=True)

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT_FILE, index=False)

    print("\nNIFTY 500 UNIVERSE")
    print("------------------")
    print(f"Total constituents: {len(df)}")

    print("\nSeries distribution:")
    print(df["Series"].value_counts().to_string())

    print(f"\nSaved universe: {OUTPUT_FILE}")

    return df


if __name__ == "__main__":

    universe = load_nifty500()

    print("\nFirst 10 stocks:")
    print(
        universe[
            ["Company Name", "Symbol", "Series", "Yahoo Symbol"]
        ].head(10).to_string(index=False)
    )
