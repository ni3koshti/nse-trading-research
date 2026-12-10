# NSE daily swing strategy backtest

Simulation dates: **2021-12-06 to 2026-12-04**. These are historical simulations, not evidence of future profitability.

## Run comparison

| Strategy | Stop | Initial capital | Final equity | Net profit | Return | Closed trades | Win rate | Max drawdown | Transaction costs |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| BREAKOUT | 1.5x | ₹1,000,000 | ₹1,507,501 | ₹507,501 | 50.75% | 244 | 26.6% | -21.75% | ₹62,873 |
| BREAKOUT | 2.0x | ₹1,000,000 | ₹1,935,330 | ₹935,330 | 93.53% | 219 | 32.9% | -13.90% | ₹72,893 |
| BREAKOUT | 2.5x | ₹1,000,000 | ₹2,276,620 | ₹1,276,620 | 127.66% | 181 | 42.0% | -12.43% | ₹61,201 |
| PULLBACK | 1.5x | ₹1,000,000 | ₹1,464,479 | ₹464,479 | 46.45% | 195 | 28.2% | -17.54% | ₹76,402 |
| PULLBACK | 2.0x | ₹1,000,000 | ₹1,880,737 | ₹880,737 | 88.07% | 205 | 30.7% | -9.23% | ₹77,253 |
| PULLBACK | 2.5x | ₹1,000,000 | ₹2,153,955 | ₹1,153,955 | 115.40% | 206 | 35.0% | -8.67% | ₹75,475 |

Full metrics are in `strategy_comparison.csv`; each run has a trade-history CSV and daily equity-curve CSV.
Trade-history files include excluded candidate signals and data exclusions with explicit reasons. Open positions at the end remain open and are marked to market.

## Detailed run metrics

### BREAKOUT: ATR 1.5x

- Capital: initial ₹1,000,000; final marked equity ₹1,507,501; net profit ₹507,501 (50.75%); CAGR 8.57%.
- P&L: realized ₹499,299; unrealized ₹8,202.
- Trades: 244 closed, 65 winners, 179 losers, 8 open at end; win rate 26.6%.
- Per trade: average winner ₹22,545; average loser ₹-5,397; average P/L ₹2,046; profit factor 1.52.
- Risk and duration: maximum drawdown -21.75%; average holding 22.9 sessions; largest win ₹190,005; largest loss ₹-22,462.
- Portfolio use: average / maximum exposure 46.4% / 91.3%; average cash utilization 52.5%.
- Costs: transaction charges ₹62,873; brokerage ₹0; slippage ₹26,563.
- Audit: 8098 engine signals; 7846 rejected signals; 10 stock/data exclusions; 4 data-gap review flags; 0 delayed max-hold exits; 0 delayed technical exits.

### BREAKOUT: ATR 2.0x

- Capital: initial ₹1,000,000; final marked equity ₹1,935,330; net profit ₹935,330 (93.53%); CAGR 14.14%.
- P&L: realized ₹922,106; unrealized ₹13,224.
- Trades: 219 closed, 72 winners, 147 losers, 10 open at end; win rate 32.9%.
- Per trade: average winner ₹29,443; average loser ₹-8,148; average P/L ₹4,211; profit factor 1.77.
- Risk and duration: maximum drawdown -13.90%; average holding 28.5 sessions; largest win ₹223,496; largest loss ₹-20,340.
- Portfolio use: average / maximum exposure 47.3% / 91.7%; average cash utilization 74.9%.
- Costs: transaction charges ₹72,893; brokerage ₹0; slippage ₹31,231.
- Audit: 8098 engine signals; 7869 rejected signals; 10 stock/data exclusions; 4 data-gap review flags; 0 delayed max-hold exits; 0 delayed technical exits.

### BREAKOUT: ATR 2.5x

- Capital: initial ₹1,000,000; final marked equity ₹2,276,620; net profit ₹1,276,620 (127.66%); CAGR 17.91%.
- P&L: realized ₹1,216,268; unrealized ₹60,351.
- Trades: 181 closed, 76 winners, 105 losers, 10 open at end; win rate 42.0%.
- Per trade: average winner ₹29,031; average loser ₹-9,430; average P/L ₹6,720; profit factor 2.23.
- Risk and duration: maximum drawdown -12.43%; average holding 34.9 sessions; largest win ₹217,401; largest loss ₹-22,899.
- Portfolio use: average / maximum exposure 46.7% / 91.9%; average cash utilization 81.8%.
- Costs: transaction charges ₹61,201; brokerage ₹0; slippage ₹26,239.
- Audit: 8098 engine signals; 7907 rejected signals; 10 stock/data exclusions; 4 data-gap review flags; 0 delayed max-hold exits; 0 delayed technical exits.

### PULLBACK: ATR 1.5x

- Capital: initial ₹1,000,000; final marked equity ₹1,464,479; net profit ₹464,479 (46.45%); CAGR 7.94%.
- P&L: realized ₹448,725; unrealized ₹15,753.
- Trades: 195 closed, 55 winners, 140 losers, 3 open at end; win rate 28.2%.
- Per trade: average winner ₹25,346; average loser ₹-6,752; average P/L ₹2,301; profit factor 1.47.
- Risk and duration: maximum drawdown -17.54%; average holding 21.0 sessions; largest win ₹232,904; largest loss ₹-15,877.
- Portfolio use: average / maximum exposure 39.0% / 92.9%; average cash utilization 53.7%.
- Costs: transaction charges ₹76,402; brokerage ₹0; slippage ₹32,990.
- Audit: 686 engine signals; 488 rejected signals; 10 stock/data exclusions; 4 data-gap review flags; 0 delayed max-hold exits; 0 delayed technical exits.

### PULLBACK: ATR 2.0x

- Capital: initial ₹1,000,000; final marked equity ₹1,880,737; net profit ₹880,737 (88.07%); CAGR 13.48%.
- P&L: realized ₹866,828; unrealized ₹13,910.
- Trades: 205 closed, 63 winners, 142 losers, 3 open at end; win rate 30.7%.
- Per trade: average winner ₹29,056; average loser ₹-6,787; average P/L ₹4,228; profit factor 1.90.
- Risk and duration: maximum drawdown -9.23%; average holding 23.1 sessions; largest win ₹208,857; largest loss ₹-19,243.
- Portfolio use: average / maximum exposure 39.6% / 91.8%; average cash utilization 63.1%.
- Costs: transaction charges ₹77,253; brokerage ₹0; slippage ₹33,316.
- Audit: 686 engine signals; 478 rejected signals; 10 stock/data exclusions; 4 data-gap review flags; 0 delayed max-hold exits; 0 delayed technical exits.

### PULLBACK: ATR 2.5x

- Capital: initial ₹1,000,000; final marked equity ₹2,153,955; net profit ₹1,153,955 (115.40%); CAGR 16.61%.
- P&L: realized ₹1,141,144; unrealized ₹12,811.
- Trades: 206 closed, 72 winners, 134 losers, 3 open at end; win rate 35.0%.
- Per trade: average winner ₹27,906; average loser ₹-6,478; average P/L ₹5,540; profit factor 2.31.
- Risk and duration: maximum drawdown -8.67%; average holding 24.8 sessions; largest win ₹168,319; largest loss ₹-19,874.
- Portfolio use: average / maximum exposure 39.5% / 91.3%; average cash utilization 68.3%.
- Costs: transaction charges ₹75,475; brokerage ₹0; slippage ₹32,522.
- Audit: 686 engine signals; 477 rejected signals; 10 stock/data exclusions; 4 data-gap review flags; 0 delayed max-hold exits; 1 delayed technical exits.

## Execution and portfolio assumptions

- Starting cash ₹1,000,000; risk budget 1.00% of current marked equity per position; maximum 10 concurrent positions; cash reserve 10.0%.
- Position size is integer shares and must fit both the cash reserve and the risk budget after estimated round-trip fees and slippage. Stop is entry fill less signal-session ATR14 × multiplier.
- Next NSE calendar session Open is the only entry attempt. A missing, invalid, or zero-volume stock bar on that date excludes the signal; entry is never deferred.
- Exit order: gap below stop at Open; previously scheduled technical exit at Open; intraday Low stop; then close-time technical-exit scheduling. Technical exit conditions are Close < EMA50 or RSI14 < 45 and execute at the next executable stock Open.
- Maximum holding period is 80 NSE sessions, counting the entry session as session one. If no executable bar exists on the expiry session, exit at the first subsequent executable Open and flag the delay; otherwise exit at the expiry-session Close.
- Candidate ordering when simultaneous: RSI14 descending, relative volume descending, then symbol alphabetically. Phase 2 provides no strategy-score field.
- Zero-volume bars are not executable for entries or exits. Valid OHLC on zero-volume dates may update a mark or technical close condition, but no fill is assumed. Missing dates are never filled; valuation carries the last observed close and flags stale marks.
- Open positions contribute daily unrealized P&L separately from realized closed-trade P&L. Daily equity is cash plus market value, before hypothetical future exit charges on open positions.
- Exposure is gross marked position value divided by equity; cash utilization is gross marked position value divided by starting capital. The equity curve separately reports actual cash balance.
- Trade history counts missing and zero-volume stock sessions while positions are open, and flags delayed technical and maximum-holding exits.

## Cost model

The following **current illustrative Zerodha-style delivery schedule is applied uniformly across all historical dates**; it is not a historical effective-dated fee reconstruction or a broker quote:
- Brokerage: ₹0.00 fixed per order plus 0.0000% of turnover, with the variable component capped at ₹0.00 (default zero for delivery).
- STT: 0.100% on buys and 0.100% on sells; NSE transaction charge 0.00307% each side; SEBI turnover fee 0.0001% each side.
- Stamp duty: 0.015% on buys; GST 18% on brokerage, exchange and SEBI charges. DP sell charge ₹15.34 per scrip per selling day already includes GST; no additional GST is applied to it.
- Slippage: 5 bps each side. Actual fills are adverse by this amount from the selected reference price.
- Rates are configurable in `backtest/config.py` and the engine CLI. NSE publishes the statutory levies and STT schedule; the Zerodha schedule is used as a broker-specific proxy. [NSE levies](https://www.nseindia.com/static/invest/first-time-investor-sebi-turnover-fees-stt-other-levies) · [Zerodha charges](https://zerodha.com/charges).

## Limitations

- **Survivorship bias:** the available universe is the current Nifty 500 constituent set and does not reconstruct historical constituents or delisted securities.
- **Corporate actions:** normalized OHLC is passed through from files downloaded with `auto_adjust=True`, but adjustment history is not independently verifiable from the stored CSVs. Adjusted historical values can affect signals, stops, and returns.
- **Data gaps:** stock-specific missing dates are not repaired. Stops and exits cannot be observed during missing bars; open positions are marked using the last available close until a new valid observation. All delayed exits and excluded signals are recorded.
- **Flagged gap review:** AEGISLOG.NS (5 missing calendar sessions within file coverage); FORCEMOT.NS (45 missing calendar sessions within file coverage); PVRINOX.NS (5 missing calendar sessions within file coverage); RRKABEL.NS (6 missing calendar sessions within file coverage)
- **Market impact / liquidity:** fixed percentage slippage does not model order-book depth, partial fills, price bands, market impact, or broker-specific order handling. This is a research simulation only; no broker orders are placed.
- Taxes on capital gains, dividends, financing, and other account-specific charges are not included.
