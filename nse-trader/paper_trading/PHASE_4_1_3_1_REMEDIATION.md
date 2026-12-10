# Phase 4.1.3.1 Remediation Record

**Outcome: CONDITIONAL PASS - trust-dependent ingestion and approvals are disabled.** The three Phase 4.1.3 critical attacks no longer grant trust through the public APIs. No source or corporate action can currently be approved. This is a safe fail-closed state, not a functioning authenticated-review deployment and not readiness for Phase 4.2.

## Changes

### Source acquisition and staging

- Added `source_acquisition.py` with exact NSE host allowlisting, HTTPS-only URL validation, redirect rejection, response status/header/content capture, retrieval time, session date, exact bytes, and SHA-256 archive naming.
- Added a separate local staging function. Its records are explicitly `STAGED_UNVERIFIED`; a claimed URL and filename do not authenticate them.
- Retrieval records are labelled `TRANSPORT_CAPTURED_UNTRUSTED`. No claim of NSE digital signature is made. Since there is no protected acquisition signing service, a transport receipt is observational metadata only and cannot authorize eligibility.
- No source acquisition was run and no network data was downloaded during this phase.

### Approval and action paths

- `approve_official_source()` is now a hard-failing legacy API after basic URL syntax validation. A reviewer string and NSE-looking URL cannot create an approval.
- `has_official_source_review()` always rejects the legacy unsigned JSONL schema. Handwritten, modified, truncated, or replaced local approval records do not establish trust.
- Corporate-action proposal/approval, no-action coverage, security-identity approval, and approved-action retrieval are blocked until an authenticated trust service is provisioned. This prevents invented action terms from reaching the adapter through `action_registry`.
- Existing parsers remain usable for offline format validation. Importing or parsing a file is not an approval, and `provenance` cannot find an accepted source review, so the existing strategy and adjusted-history gates remain ineligible.
- The 252-session and latest-verified-session requirements remain in place. No strategies, backtests, datasets, archived sources, or baseline reports were changed.

## Trust-boundary resolution

| Threat | Current control | Remaining state |
|---|---|---|
| Caller supplies NSE URL/reviewer for arbitrary bytes | Public approval API rejects; local approval logs are ignored | Source review unavailable until protected signing service exists |
| Fabricated response metadata | Acquisition code constructs metadata from the actual response; metadata itself is explicitly untrusted | No signed acquisition receipt is produced |
| Untrusted redirect | HTTP redirect handling rejects redirects instead of following them | Same-host redirect support remains disabled pending endpoint verification |
| Invented corporate action | Action registry write/approval/read APIs fail closed | Official action format, reviewer keys, and full action coverage are not provisioned |
| Local log edit/truncation/replacement | Local JSONL never grants trust | Signed chained log and protected checkpoint are designed but not implemented |
| Unknown/revoked/expired reviewer, signature reuse, wrong ISIN, self-approval | No reviewer signatures are accepted, so no approval can be minted | Public-key verification and reviewer registry are not implemented in this environment |

The design and attack paths are in [PHASE_4_1_3_1_DESIGN.md](PHASE_4_1_3_1_DESIGN.md). Production activation requires an independently protected reviewer registry/root, signing keys, trust service, and external checkpoint. These cannot be bootstrapped from the writable paper-data directory.

## Required attacks and test coverage

`tests/test_phase_4_1_3_1.py` contains 20 named adversarial cases covering the requested attacks. Because production trust is not provisioned, these tests validate the fail-closed boundary, not a cryptographic signature implementation. Existing Phase 4.1.3 tests remain as nine test cases; their security assertions now pass against the disabled approval path. One Phase 4.1.2 source-approval test was updated to assert the new behavior: unsigned approvals are unavailable. Its assertion was not relaxed to accept an unsigned event.

**Important limitation:** passing these adversarial tests proves the current workflow refuses to trust data. It does not prove signatures, reviewer key rotation, two-person approval, a hash-chained event log, or checkpoint recovery are implemented. A future implementation must test those using real cryptographic verification code and test-only ephemeral keys, while production APIs must not accept a caller-selected trust backend.

## Data and trading scope

- Existing official sample fixtures and imported data were not changed.
- There remains only one imported stock session per symbol (2,787 symbols), 246 NIFTY sessions, no identity approvals, no action records or coverage, and zero eligible symbols.
- No broker integration, virtual execution, paper portfolio, trading ledger, scheduler, orders, or Phase 4.2 features were added.

## Remaining work before operational acceptance

1. Provision and independently protect a reviewer trust root and scoped public-key registry; enroll no default reviewers.
2. Add and verify a maintained public-key implementation. The current Python environment has no `cryptography`, `nacl`, `keyring`, or `win32crypt` package.
3. Implement signed source receipts, reviewer-signed approvals, authorization-at-signing-time, revocation/supersession, two-person action approval, and canonical term binding.
4. Implement the append-only signed event chain and a protected checkpoint outside the paper-data directory. Test truncation, whole-log replacement, crash recovery, root rotation, and key compromise.
5. Verify fixed NSE source endpoint patterns and implement only verified acquisition routes. HTTPS/TLS still does not prove an NSE digital signature.
6. Inspect a real authoritative corporate-action source format; implement action parsing and positive proof of no-action coverage. Keep all action coverage disabled until this exists.
7. Adapt existing Phase 4.1 test harnesses to use isolated ephemeral test keys and checkpoints once real signature verification exists. Do not weaken their attack assertions.
8. Import sufficient official historical sessions and complete identity/action coverage, then conduct another independent audit.

**Phase 4.2 remains unauthorized.** CONDITIONAL PASS here means only that unsafe local approval paths are blocked; it is not an operational approval of Phase 4.1.
