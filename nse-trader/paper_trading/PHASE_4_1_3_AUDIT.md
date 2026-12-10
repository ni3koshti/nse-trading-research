# Phase 4.1.3 Independent Audit

**Decision: FAIL.** The Phase 4.1 data foundation is not fail-closed for source authenticity or corporate-action provenance. The adversarial tests reproduce three critical trust bypasses. Do not authorize Phase 4.2 or use the adapter for signal generation until these findings are remediated and independently retested.

This audit did not modify strategy definitions, backtest engines, historical research datasets, baseline reports, or archived official NSE source files. No market data was downloaded or bulk imported. Several fail-closed refinements to the Phase 4.1 data-foundation code were made during the audit; see “Changes made during this audit.”

## Scope and evidence

Inspected `DATA_POLICY.md`, `schema.py`, `ingest.py`, `storage.py`, `provenance.py`, `action_registry.py`, `corporate_actions.py`, `adjusted_history.py`, `strategy_adapter.py`, `cli.py`, Phase 4.1.2 tests, offline fixtures, and current `data/paper_trading` imports. The repository has no tracked Git baseline for these project paths (`git status` reports `nse-trader/` as untracked), so a meaningful tracked diff cannot be produced; current file contents and the tests were inspected directly.

Verified fixtures are an official NSE CM-UDiFF final Bhavcopy ZIP dated 2026-12-04 (SHA-256 `cb12f47b2b9924e993f110fdf6434f67419f4dd9f7d62b0d4ea13a6cf9ec73d5`) and an official NSE NIFTY 50 export with 246 sessions through 2026-12-04 (SHA-256 `9b6bb76449e45d2e09d49111719fc71ddecaa0c87bad3420ec9fb956eac723f4`). These verify the parsers against sample formats; they do not establish the authenticity of arbitrary future imports or historical coverage.

## Findings by severity

### Critical - source approval can be self-issued for arbitrary bytes

`storage.approve_official_source()` checks that the caller supplied an HTTPS URL on an NSE domain and a nonempty reviewer string, then writes an approval row bound to the archived digest. It does not verify the URL served those bytes, verify a signature, or authenticate the reviewer. `has_official_source_review()` trusts matching JSONL fields. A caller can archive arbitrary/Yahoo-like bytes with a caller-selected `provider="NSE CM UDiFF"`, call the approval API with `https://www.nseindia.com/all-reports`, and pass the source-review check. A caller can also write the matching JSONL event directly.

References: `storage.py:111-130` (`approve_official_source`); `storage.py:133-160` (`has_official_source_review`); `storage.py:25-65` (`archive_source` caller-supplied provider); `provenance.py:36-39, 74-79, 111-115` (eligibility consumes that review).

Reproduction: run the new tests `test_public_approval_api_rejects_arbitrary_bytes_with_nse_url` and `test_handwritten_source_review_event_cannot_establish_trust`. Both fail because the forged approval is accepted. Hashing proves the archived bytes have not changed since archival; it does not prove who published them or who reviewed them.

### Critical - arbitrary corporate-action source can alter adjusted history

`action_registry.record_action()` only verifies that cited bytes are archived and their digest matches. It does not require an official-source review, validate a corporate-action file schema, or establish that the stated terms exist in the source. `approve_action()` accepts caller-entered `verified_terms` and approver text. `approved_actions()` rechecks the archived digest, but not source authenticity/review. Consequently an invented CSV can be archived with an `NSE Corporate Action` provider label, registered as a dividend/split, approved, and applied by `strategy_adapter` to historical indicator bars. Coverage records require a source review, but that review is forgeable (above), and a coverage record does not parse/validate the official records or prove completeness.

References: `action_registry.py:21-61` (`record_action`, `approve_action`); `action_registry.py:64-88` (`record_coverage`); `action_registry.py:140-164` (`approved_actions`); `adjusted_history.py:25-29`; `strategy_adapter.py:25-29`.

Reproduction: `test_action_registry_rejects_arbitrary_unreviewed_source` fails; `record_action()` accepts the invented synthetic action source. This can change EMA, RSI, MACD, ATR, and resulting signals. No verified NSE corporate-action records or coverage were found in the data directory.

### High - stale stock history could qualify for a later signal date

Before this audit, `signal_eligibility()` checked the count of observed bars and that their dates existed in the imported Nifty calendar, but did not require a current stock bar. A 252-row stock history from an old period could therefore qualify when the calendar and `as_of_date` extend later. Added a fail-closed comparison requiring the latest bar to match the latest verified session in the calendar. The new synthetic regression passes and reports `stale_stock_history` for stale records.

References: `provenance.py:159-181`. Test: `test_stale_history_cannot_become_eligible_for_later_as_of_date`.

### High - 252 rows are not proof of 252 complete valid sessions

Eligibility counts observed rows (`len(bars)`) and checks that each is a date in the imported index calendar. It does not compare the stock's session dates with the verified calendar across the required history or quantify missing in-period sessions. Missing dates are not forward-filled, which is correct, but gaps can remain unreported and a stock can still pass the minimum after accumulating 252 nonconsecutive bars. The current one-session stock sample is too short to exercise a full-history gap case. Add explicit missing-session diagnostics and a policy for whether such gaps block eligibility.

References: `provenance.py:37-71, 159-181`; `strategy_adapter.py:16-43`.

### High - security identity evidence is still only as trustworthy as source approval

Identity approvals now bind one exact session to the symbol, ISIN, instrument ID, and archived CM row; eligibility checks the identity for every selected bar and blocks a mixed identity history. Those are useful controls. But because source approval is forgeable, the archived row is not independently established as an NSE record. There is also no point-in-time NSE security master or suspension/delisting status source. One-session approvals cannot establish identity continuity for historical intervals not imported and reviewed.

References: `action_registry.py:91-125`; `provenance.py:169-177`.

### Medium - identical identity approvals can be appended repeatedly

Conflicting symbol/date identity approvals are rejected, but an exact duplicate approval is appended again. This does not by itself mix identities, but makes the audit log non-idempotent and obscures review counts. Add exact duplicate detection or explicit idempotent behavior.

Reference: `action_registry.py:107-125`.

### Medium - imported index dates are not a completeness certificate

The actual NIFTY CSV parser is verified against the attributed official sample, and imported dates are rechecked against archived bytes. Eligibility uses those imported dates as its calendar. The current sample is 246 sessions, shorter than the 252-session stock requirement, and there is no separate verified exchange calendar to establish that a longer CSV is complete or that an omitted index date is a holiday. A source file's official origin and full requested date coverage must be validated before its dates can certify the stock calendar.

References: `ingest.py:184-223`; `provenance.py:88-126, 163-169`.

### Medium - adjustments are mathematically tested, but adjustment authority is not

The arithmetic behaves as documented: split/bonus multiply prior OHLC by the inverse share ratio and volume by the share ratio; dividends use `(previous close - dividend) / previous close` and leave volume unchanged. Adjustments only touch bars before ex-date. Announcements are converted to Asia/Kolkata before the 15:30 close cutoff, and date-only announcements are delayed. Duplicate economic actions are rejected. However, these controls validate a `CorporateAction` object's fields, not trusted source evidence; fabricated actions can still pass registry approval. Direct callers can also construct `CorporateAction` values and call `apply_as_of_adjustments()` without registry proof, so that low-level function must remain internal or require verified action objects if used beyond tests.

References: `corporate_actions.py:56-99, 101-165`; `action_registry.py:21-61, 140-164`.

## Audit checks

| Area | Result | Evidence |
|---|---|---|
| Exact source-byte hashing, tamper detection, archive containment | PASS with scope limit | `ingest.py:54-66`, `storage.py:74-109`; existing archive tamper/path tests pass. Does not authenticate publisher. |
| UDiFF schema, ZIP structure, BizDt, SttlmPric, EQ filtering, duplicates | PASS for verified fixture | `ingest.py:85-180`; actual official ZIP fixture tests pass. |
| Nifty CSV parser | PASS for sample format only | `ingest.py:184-223`; official 246-row fixture test passes. Full calendar completeness remains unverified. |
| Source review authenticity | FAIL | Public approval and handwritten ledger bypasses reproduced. |
| Security identity | FAIL pending source trust and point-in-time master | Per-session matching exists, but source authenticity and historical status are unverified. |
| Corporate-action source/terms/coverage provenance | FAIL | Arbitrary source accepted by action registry; no actual actions or coverage imported. |
| Action timing and arithmetic | PASS for tested synthetic cases | UTC after-close, split, bonus, dividend, duplicate, and date-only tests pass. Synthetic fixtures are not NSE records. |
| Raw/adjusted separation and Yahoo exclusion | PASS in adapter design, conditional on provenance | Adapter reads persisted raw imports and applies actions separately; it does not accept caller rows. Source approval flaw undermines the input trust claim. |
| Minimum history and stale data | PASS after audit correction | Minimum cannot be lowered below 252; latest bar must match latest verified calendar session. |
| Historical readiness | BLOCKED | One NSE stock session per symbol; 2,787 symbols; zero symbols with 252 sessions; Nifty has 246 sessions; no security approvals, action coverage, or action records; zero eligible symbols. |

## Data readiness snapshot

Current local imports contain two raw import CSVs representing one unique stock session (2026-12-04) and 2,787 symbols, each with one row. Thus **0 symbols have 252 sessions and 0 symbols are eligible**. There is one imported official NIFTY series with **246 sessions** (2025-12-08 through 2026-12-04), two source-review rows, and **0** identity approvals, corporate-action coverage records, or corporate-action records. No unverified Yahoo history is joined by the paper-trading adapter; existing Yahoo-adjusted research files are not used. The two identical raw import outputs do not add sessions.

These counts are observed local files, not a claim of complete historical readiness. Missing stock sessions are not filled; current data is insufficient to quantify historical gaps or suspended/delisted periods.

## Changes made during this audit

- `storage.py`: malformed/blank approval rows now fail closed. This does not prevent a valid-looking forged approval.
- `provenance.py`: reject non-SHA256-shaped manifest lookup values; fail closed on malformed evidence records; require at least 252 sessions; block mixed ISIN/instrument histories; add latest-bar freshness gate.
- `corporate_actions.py`: compare public announcement timestamps in Asia/Kolkata and reject duplicate economic action records.
- `action_registry.py`: reject duplicate economic actions by symbol/type/ex-date; require reviewed source for coverage; require single-session source-backed identity approvals and reject conflicting identities. Exact duplicate identity approvals remain accepted.
- Added `tests/test_phase_4_1_3.py` with synthetic adversarial cases. Three tests are intentionally failing because they reproduce unresolved security findings.

## Test results

- New Phase 4.1.3 adversarial tests: **9 run, 6 passed, 3 failed**. Failures: arbitrary bytes can receive public NSE source approval; a hand-written approval ledger is trusted; an arbitrary corporate-action CSV can be registered.
- Existing Phase 4.1.2 paper-trading tests: **23 passed**.
- Strategy signal tests: **6 passed**.
- Backtest tests: **17 passed**.
- Walk-forward tests: **5 passed**.
- Full repository suite: **381 run, 379 passed, 2 failed**. The failures are `test_repo.Repo.test_no_em_dashes_and_no_personal_email` (existing Phase 3.1 report contains an em dash) and `test_repo.Repo.test_root_matches_the_reel` (repository layout includes `nse-trader/` and `trader/`). These are the previously known unrelated failures; no existing test was modified.

Commands:

```powershell
python -m unittest discover -s nse-trader\paper_trading\tests -p test_phase_4_1_3.py -v
python -m unittest discover -s nse-trader\paper_trading\tests -p test_phase_4_1_2.py -v
python -m unittest discover -s tests -p test_strategy_signals.py -v
python -m unittest discover -s tests -p test_nse_backtest.py -v
python -m unittest discover -s tests -p test_walk_forward.py -v
python -m unittest discover -s tests -v
```

## Required work before another acceptance review

1. Define a real trust root for source approvals (authenticated reviewer identity and tamper-evident/signed approvals, or a constrained manual review process that cannot be invoked as a generic public metadata writer). Validate that the approved source content and date match the referenced official NSE source. A URL hostname alone is insufficient.
2. Make corporate-action ingestion parse a documented official source and bind each approved action and no-action coverage interval to verifiable source records. Approval must not rely on caller-supplied provider labels or free-form terms alone.
3. Add an authoritative point-in-time security master/status process covering symbol/ISIN/instrument changes, delisted and suspended securities, with explicit duplicate approval handling.
4. Define and implement missing-session/gap diagnostics and verified calendar completeness. Keep absent bars absent; do not silently interpolate.
5. Import at least 252 real official stock sessions and sufficient official NIFTY sessions, with per-session source hashes, identity approvals, and complete verified corporate-action/no-action coverage. Then demonstrate zero unexplained validation errors and eligible-symbol counts through a fresh independent audit.
6. Re-run the red Phase 4.1.3 tests and all regression suites after fixes. Do not interpret the present passing parser/arithmetic tests as proof of readiness.

No Phase 4.2 functionality, virtual execution, portfolio ledger, scheduler, broker/API connection, or order placement was implemented.
