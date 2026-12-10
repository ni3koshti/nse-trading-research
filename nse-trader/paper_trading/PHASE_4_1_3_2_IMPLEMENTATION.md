# Phase 4.1.3.2 Implementation Record

## What is implemented

- Ed25519 key parsing, signing and verification through the pinned PyCA dependency.
- Explicit production root bootstrap, root-signed reviewer registry, reviewer roles/expiry/revocation, approval event signatures, two-person corporate-action/coverage approvals, hash-linked event log and external root-signed checkpoint.
- Source review is bound to content-addressed archived bytes and re-hashes them at verification. Identity/action/coverage approval APIs bind signed events to source hashes and exact IDs/terms.
- Trust gates in provenance, import/storage and action registry consume active, checkpointed cryptographic records rather than caller-provided booleans or URL strings.
- A separate operator CLI prompts for passphrases and exposes explicit root/reviewer key management and signature/checkpoint steps. It has no network, broker, order, strategy, or portfolio functionality.
- Offline cryptographic trust tests exercise legitimate approvals and adversarial cases. All fixtures are synthetic and do not represent NSE data.

## Operator workflow

Run commands from the repository root with the project root on `PYTHONPATH`; on PowerShell:

```powershell
$env:PYTHONPATH = (Resolve-Path .\nse-trader).Path
python -m paper_trading.trust_cli --help
```

Provisioning is deliberately manual and one-time. Choose an encrypted root private-key path on offline media (never under this checkout or the data directory):

```powershell
python -m paper_trading.trust_cli init-root --private-key E:\NSETrustOffline\root-private.pem --data-root C:\Trading\PaperData
```

Compare the printed fingerprint out of band before an administrator pins it. The trust store is `C:\ProgramData\NSEPaperTrust`; create `HKLM\SOFTWARE\NSEPaperTrust` and set string value `RootFingerprint` to the verified 64-character lowercase fingerprint. Do not copy a fingerprint from the same machine as the sole verification. Provisioning requires Windows administrator access and is not performed by this repository change.

Create and register a reviewer key only after identity and role checks:

```powershell
python -m paper_trading.trust_cli new-reviewer-key --private-key E:\NSETrustOffline\reviewer-source.pem --public-key E:\NSETrustOffline\reviewer-source.pub --data-root C:\Trading\PaperData
python -m paper_trading.trust_cli register-reviewer --root-private-key E:\NSETrustOffline\root-private.pem --reviewer-id source-reviewer-01 --public-key E:\NSETrustOffline\reviewer-source.pub --roles source_reviewer --expires-at-utc 2027-12-31T23:59:59+00:00
```

For each candidate import, a trusted data steward must first build a draft through `paper_trading.trust.approval_draft` from the verified import metadata. Reviewers inspect the exact archived file and draft independently. Use `sign_approval_payload` (or the CLI `sign-payload`) on an offline reviewer machine. High-impact action and coverage events need two distinct reviewer signatures in one envelope. Pass source approvals through `storage.approve_official_source`, index approvals through `storage.approve_official_index_source`, and identity/action/coverage approvals through the typed functions in `action_registry.py`. Each typed operation checks source bytes and exact identifiers/terms before appending. For correction, draft a revocation against the earlier `event_hash`, obtain an administrator signature, and append it through `revoke-approval`; the previous approval remains in the hash chain. The offline root then runs:

```powershell
python -m paper_trading.trust_cli checkpoint --data-root C:\Trading\PaperData\trust --root-private-key E:\NSETrustOffline\root-private.pem
```

An event is not trusted until the checkpoint is valid. A signature or event draft is not proof of official source authenticity; the human source review must establish that from NSE-published material.

## Dependency and test commands

Install `nse-trader/paper_trading/requirements-trust.txt` (`cryptography==51.0.1`). Run focused tests with:

```powershell
python -m unittest nse-trader.paper_trading.tests.test_phase_4_1_3_2 -v
```

Run the existing Phase 4.1.2/4.1.3/4.1.3.1, strategy, backtest, walk-forward and full repository suites separately. Record pre-existing failures rather than changing unrelated tests.

## Acceptance status

The cryptographic code and synthetic positive/negative paths can be tested offline. Production trust provisioning is not done: no root or reviewer keys were generated in the project, no independent fingerprint was pinned in HKLM, and there are no imported/approved official historical data files or complete corporate-action coverage. Therefore this implementation is suitable for another independent code audit only; it does not authorize data eligibility or Phase 4.2.
