
# Indian stock market scanner configuration

# Start with a small test universe
STOCKS = [
    "RELIANCE.NS",
    "HDFCBANK.NS",
    "ICICIBANK.NS",
    "INFY.NS",
    "TCS.NS",
    "PERSISTENT.NS",
    "TATAPOWER.NS",
    "SBIN.NS",
    "LT.NS",
    "BHARTIARTL.NS",
]

# Technical indicator settings
EMA_SHORT = 20
EMA_LONG = 50
RSI_PERIOD = 14
VOLUME_AVG_PERIOD = 20

# Strategy conditions
RSI_MIN = 55
RELATIVE_VOLUME_MIN = 1.5