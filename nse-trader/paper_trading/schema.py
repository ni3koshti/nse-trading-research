"""Verified source schemas and conservative ingest policy."""

UDIFF_FIELDS = (
    "TradDt", "BizDt", "Sgmt", "Src", "FinInstrmTp", "FinInstrmId", "ISIN",
    "TckrSymb", "SctySrs", "XpryDt", "FininstrmActlXpryDt", "StrkPric", "OptnTp",
    "FinInstrmNm", "OpnPric", "HghPric", "LwPric", "ClsPric", "LastPric",
    "PrvsClsgPric", "UndrlygPric", "SttlmPric", "OpnIntrst", "ChngInOpnIntrst",
    "TtlTradgVol", "TtlTrfVal", "TtlNbOfTxsExctd", "SsnId", "NewBrdLotQty",
    "Rmks", "Rsvd1", "Rsvd2", "Rsvd3", "Rsvd4",
)

# Current NSE field-format workbook's Standard Value List: these values are
# verified standards. Stock series itself is a four-character field, not a
# UDiFF enumerated list. EQ is an observed valid series and our explicit
# paper-universe policy; other valid series are excluded rather than rejected.
SEGMENT_CM = "CM"
SOURCE_NSE = "NSE"
INSTRUMENT_STOCK = "STK"
SESSION_IDS = frozenset({"I1", "F1", "I2", "F2"})
PAPER_EQUITY_SERIES = frozenset({"EQ"})
NSE_EQUITY_SERIES = frozenset({"EQ", "SM"})

# Headers verified from the official NSE CSV export (spaces stripped before
# comparison). Display-table headings are not the export schema.
NIFTY_CSV_FIELDS = (
    "Date", "Open", "High", "Low", "Close", "Shares Traded", "Turnover (₹ Cr)",
)

PRICE_FIELDS = ("OpnPric", "HghPric", "LwPric", "ClsPric")

# UDiFF workbook requirements: BizDt is mandatory; SttlmPric is mandatory for
# CM cash-market records.
UDIFF_REQUIRED_CM_FIELDS = frozenset({"BizDt", "SttlmPric"})
