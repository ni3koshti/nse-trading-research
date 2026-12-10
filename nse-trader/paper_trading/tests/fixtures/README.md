# Official NSE test fixture attribution

`official_nse_nifty50_2025-12-07_to_2026-12-07.csv` was downloaded on
2026-12-07 (IST) from the National Stock Exchange of India Historical Index
Data export, with index `NIFTY 50` and the displayed one-year date range
2025-12-07 through 2026-12-07:

https://www.nseindia.in/reports-indices-historical-index-data

The CSV is retained as a small parser-verification sample (15,893 bytes,
246 rows). It contains actual official export rows through the latest available
session, 2026-12-04. SHA-256:
`9b6bb76449e45d2e09d49111719fc71ddecaa0c87bad3420ec9fb956eac723f4`.

The NSE Bhavcopy fixture is an actual official CM UDiFF final ZIP dated
2026-12-04. No corporate-action test fixture represents an actual NSE action;
corporate-action arithmetic cases are synthetic.
