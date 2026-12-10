# Phase 4.1.3.4 Remediation Report

## Outcome

**Conditional code remediation; production acceptance remains blocked.** The repository now contains a fail-closed HTTPS witness client, receipt and local trust verification, stronger root/reviewer handling, Windows ACL/reparse-point checks and a provisioning helper, plus corporate-action identity binding. There is no independently administered witness endpoint configured and the production Windows trust directory/HKLM key were not provisioned or verified. Accordingly, this report does not claim live rollback resistance, trusted timestamp service, or deployed ACL protection. Phase 4.2 remains unimplemented.

## Finding disposition

| Phase 4.1.3.3 finding | Remediation in this change | Status / evidence limit |
|---|---|---|
| F-01: full local rollback and unsafe inherited storage | Production context requires signed witness state and checkpoint receipt matching local log, checkpoint, root and registry; trust directory and registry ACL checks; script provisions explicit DACLs. | Client checks implemented. No live witness or actual target ACL was available; external property is unverified. |
| F-02: expired-key backdating | Production event verification uses witness `received_at_utc` bound to the exact reviewer-signed event hash; replay against another event is rejected. | Offline receipt verification tested. No real trusted-time service was available. |
| F-03: duplicate reviewer keys | Root-signed fingerprint history rejects active duplicates and historical/revoked key reuse; every signed event checks distinct IDs and fingerprints. | Verified in synthetic registry tests. |
| F-04: unauthenticated submitter | Production approval drafts bind the current Windows SID; append and historical verification reject missing or self-approving submitters. Revocation drafts also bind the current SID. | Code path is fail-closed; actual production identity mapping is unconfigured. |
| F-05: duplicate/colliding JSON keys | Strict parser rejects duplicate and NFC-equivalent keys; canonical mapping normalizes text and rejects collisions/non-string keys. | Offline tests pass. |
| F-06: unsupported root registry schema | Root registry/checkpoint schema versions are checked before use. | Existing adversarial regression now passes. |
| F-07: action identity substitution | Action proposal and signatures bind symbol, ISIN, instrument ID, event terms, ex-date, source hash/record and schema. Approved actions require a matching signed security-identity event covering ex-date, and affected raw bars must match identity. | Synthetic attack tests pass. No actual action record is approved/imported. |
| F-08: local key storage/root lifecycle | Fixed ProgramData/HKLM locations, write-ACE and reparse checks, private-key ACL check, and a non-executed provisioning script. Production bootstrap imports an already generated offline root public key and checks its registry pin. | Script and checks are not executed; target ACL and key lifecycle remain deployment gates. |
| F-09: Unicode ambiguity | NFC canonical text representation and duplicate normalized JSON-key rejection. | Canonical equivalence/collision tests pass. |

The earlier Phase 4.1.3.3 test cases for TEST-only full local rollback, backdated approval, and submitter identity remain marked as expected failures because that test fixture intentionally uses local TEST trust and has no production witness receipt or Windows operator principal. They are not evidence of production safety. New Phase 4.1.3.4 tests exercise receipt/digest/time validation offline only.

## Files created or modified

Created:

- `PHASE_4_1_3_4_REMEDIATION_PLAN.md`
- `PHASE_4_1_3_4_SECURITY_DESIGN.md`
- `PHASE_4_1_3_4_REMEDIATION.md`
- `canonical.py`
- `witness.py`
- `windows_security.py`
- `ops/Provision-NseTrustStorage.ps1`
- `tests/test_phase_4_1_3_4.py`

Modified:

- `trust.py`
- `storage.py`
- `action_registry.py`
- `corporate_actions.py`
- `trust_cli.py`
- `tests/test_phase_4_1_2.py` and `tests/test_phase_4_1_3.py` to give synthetic corporate actions explicit identity fields
- `tests/test_phase_4_1_3_3.py` to remove expected-failure labels from now-fixed controls and assert NFC canonical equivalence

No strategies, backtest engine, historical datasets, baseline reports, production trust keys or external service were modified or provisioned.

## Test evidence

The new offline suite `python -m unittest nse-trader.paper_trading.tests.test_phase_4_1_3_4 -v` passes 15 tests. The complete Phase 4.1 trust set command (`python -m unittest nse-trader.paper_trading.tests.test_phase_4_1_2 nse-trader.paper_trading.tests.test_phase_4_1_3 nse-trader.paper_trading.tests.test_phase_4_1_3_1 nse-trader.paper_trading.tests.test_phase_4_1_3_2 nse-trader.paper_trading.tests.test_phase_4_1_3_3 nse-trader.paper_trading.tests.test_phase_4_1_3_4 -q`) passes 117 tests with 3 expected failures. Those expected failures are the TEST-only full rollback, backdated-expired-key, and authenticated-submitter cases, which cannot prove production witness/Windows behavior. The full repository command `python -m unittest discover -s tests -q` last ran 381 tests: 379 passed and the two previously known repository failures remain (`test_no_em_dashes_and_no_personal_email` finds an em dash in the existing Phase 3.1 audit report, and `test_root_matches_the_reel` expects the old US-only root layout). The four fixture errors from the first pass were corrected by adding explicit synthetic identity evidence to the NSE Phase 4.1 test helper; the focused `tests.test_paper_trading_data` suite passed all 16 tests. `python -m pytest -q` could not run because pytest is not installed. These failures do not establish or negate the unverified external-service properties.

## Remaining operational limitations and required work

1. Select and deploy a separately administered HTTPS append-only witness that implements the documented monotonic compare-and-swap protocol, immutable retention, signed state, exact-event receipts and trusted UTC receipt time. Configure separate server administration and mTLS client credentials; test rollback, replay, outage, fork and interrupted-write recovery against it.
2. Provision `C:\ProgramData\NSEPaperTrust` and `HKLM:\SOFTWARE\NSEPaperTrust` using the reviewed helper only after witness provisioning. Verify effective DACLs on the target Windows host and test reparse-point, broad-user-write and modified-pin rejection. The script was not run.
3. Generate and retain the root key offline, install only its public key and fingerprint through an approved process, and test backup/rotation/recovery. No key was generated by this remediation.
4. Register reviewer keys with controlled operator-SID mapping and organizational two-person separation. Distinct public keys alone do not establish distinct humans.
5. Establish source-backed action identity and exact official terms. No corporate actions were imported or approved in this phase.

Until items 1 and 2 are independently verified, **full rollback rejection, trusted timestamp authorization and protected Windows storage are not established**. Do not enable signal eligibility or proceed to Phase 4.2 on the basis of code tests alone.
