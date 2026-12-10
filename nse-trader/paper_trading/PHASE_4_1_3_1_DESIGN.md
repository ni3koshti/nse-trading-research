# Phase 4.1.3.1 - Trusted Source and Reviewer Architecture

**Status:** Design complete; implementation is not started in this document.  
**Scope:** Replace the Phase 4.1 source-review and corporate-action trust model. No Phase 4.2 functionality is included.

## 1. Current trust boundaries and attack paths

The Phase 4.1.3 audit found that the system currently treats caller-written claims as authority:

1. `storage.archive_source()` accepts `provider` and adjustment labels from its caller. It hashes and content-addresses the bytes correctly, but those labels do not establish an origin.
2. `storage.approve_official_source()` accepts a caller-selected URL and reviewer string. It checks only that the URL host looks like NSE, then writes a JSONL event. `has_official_source_review()` treats a matching local JSONL event as approval. Both the API and direct file write are forgeable.
3. `action_registry.record_action()` binds a proposed action to archived bytes but does not prove that the bytes are official or that the action terms appear in them. `approve_action()` accepts free-form reviewer and terms. `approved_actions()` verifies the archive hash, but not a signed human decision.
4. Eligibility, identity approvals, and action coverage consume these local records. Therefore fake source and reviewer claims can reach `provenance.signal_eligibility()`, `adjusted_history.write_adjusted_indicator_history()`, and `strategy_adapter.strategy_input_rows()`.
5. The chain of ordinary files under the writable paper-data directory has no independent head checkpoint. A locally written hash chain would still be replaceable in full.
6. `corporate_actions.apply_as_of_adjustments()` is a pure transformation that accepts action objects. It is safe only when its production callers obtain those objects from a verified approval path; direct callers can construct an object themselves.

The previous audit's three critical reproductions are retained in `tests/test_phase_4_1_3.py`. They are security regressions to make pass, not tests to remove or relax.

## 2. Threat model and trust labels

### In scope

- Caller-supplied or forged provider labels, source URLs, response metadata, hashes, reviewer names, approvals, and corporate-action terms.
- Arbitrary local CSV/ZIP files presented as official data.
- Redirects to an untrusted host, altered archived bytes, reused signatures, log editing/truncation/replacement, revoked or unauthorized keys, duplicate/conflicting action records, and missing evidence.
- Ordinary users/processes that can write the paper-data directory but cannot administer the protected trust service, reviewer keys, root key, or external checkpoint.

### Out of scope

- A compromised Windows administrator/kernel, compromised NSE/TLS public-key infrastructure, malicious authorized reviewers acting within their authorized role, compromised reviewer private keys before revocation, or compromised protected trust service. The application must report these limits rather than claiming absolute authenticity.

### Explicit trust states

Every source has a state, rather than a boolean `verified` field:

1. `STAGED_UNVERIFIED`: bytes and a submitter's claims are retained; no consumer may parse them as trusted input.
2. `NSE_TRANSPORT_ACQUIRED`: the acquisition service itself fetched exact bytes over validated HTTPS from an exact allowlisted host and source-specific URL template, recorded HTTP evidence, hashed and archived the response, and signed an acquisition receipt. This proves the application's transport observation, **not an NSE digital signature**.
3. `MANUAL_SOURCE_REVIEWED`: a reviewer independently retrieved the referenced source document from an official NSE page, compared the original bytes/document and date to the staged hash, and signed a review statement. Manual review is visibly distinct from automated transport acquisition.
4. `APPROVED_FOR_USE`: required authorized reviewer signatures and the protected approval-log checkpoint verify. Only this state can feed the critical consumers.
5. `REVOKED` or `SUPERSEDED`: a signed later event disables the former decision. Historical events remain intact.

No record is called “NSE digitally verified” unless NSE actually supplies a verifiable digital signature and the implementation validates it. HTTPS and a human review are separate, named evidence types.

## 3. Proposed components and data flow

### Trust service and trust root

Add an internal trust-verification boundary used by all import, approval, action, and eligibility APIs. Production consumers call a verifier that reads the protected trust registry, signed event chain, archived bytes, and independent checkpoint. They do not accept an injected public key, reviewer, URL, provider label, approval boolean, or approval-log path as proof.

The production deployment requires a Windows trust service identity separate from the ordinary import process. The service is the only identity allowed to append approval events or update the checkpoint. ACLs protect its configuration and checkpoint outside `data/paper_trading`. The importer may stage bytes, but cannot mint receipts or approvals. This boundary does not defend against a local administrator or service compromise.

The trust registry contains reviewer key ID, public key, role/scopes, `valid_from_utc`, `valid_until_utc`, status, and revocation/supersession events. A separate offline root key signs registry enrollment and changes. The application has no default reviewer and cannot bootstrap a trust root from the data directory. Initial enrollment requires an administrator to verify reviewer key fingerprints out of band and configure the protected service store.

Reviewer signatures use an audited public-key implementation (planned: Ed25519 through the maintained `cryptography` package). Private keys must not be in Git, source-controlled configuration, or the paper-data directory. Production key custody is through a hardware-backed key or OS-protected credential store; key export is disabled where supported. The current environment does not have `cryptography`, `nacl`, `keyring`, or `win32crypt` installed. The implementation must add an explicit dependency and fail closed when it is missing; it must not substitute home-grown crypto or unsigned approvals.

### Official NSE source acquisition

Add `source_acquisition.py` with fixed source-type methods, not a generic `fetch(url)` API. The policy contains exact allowed hosts (initially only verified NSE hosts such as `www.nseindia.com`, `nseindia.com`, `nsearchives.nseindia.com`, `www.nseindia.in`, and `nseindia.in`) and source-specific path/query templates established from actual NSE downloads. Host matching is exact; arbitrary subdomains are not implicitly trusted.

The HTTP client requires HTTPS with normal certificate and hostname validation. Redirects are disabled by default; if a verified NSE workflow requires one, every hop is inspected and must remain HTTPS on the exact host allowlist. The acquisition service creates the response record from the actual HTTP response; caller-supplied status, headers, content type, timestamp, or body metadata is never accepted. It records requested/final URL, redirect chain, UTC retrieval time, status, content type, selected response headers, byte count, source type/session or date range, filename as a display field only, and SHA-256. It archives the exact response bytes, re-hashes the archived bytes, validates the source-specific file format/date, and signs an acquisition receipt over the canonical response record and byte hash.

An NSE-looking filename, CSV header, caller-supplied URL, or metadata object cannot produce `NSE_TRANSPORT_ACQUIRED`. A successful HTTPS response is transport evidence only. The receipt signing key is distinct from reviewer keys and accessible only to the protected acquisition service.

### Manual/offline staging

Add `manual_staging.py` to archive exact local bytes into a staging area and record their hash with state `STAGED_UNVERIFIED`. Staging does not set a provider, official-source, adjustment, or approval status. It does not call the official raw/index parsers as a trusted import and does not create trusted imported bars.

An authorized reviewer must independently navigate to an official NSE source, verify the source document and session/range, compare it with the staged bytes, and sign the exact hash plus source reference and review statement. Where byte-for-byte comparison cannot apply (for example an official web table), the reviewer must attach the original source evidence and an explicit field/date comparison; a second reviewer is required for this exception. The record remains `MANUAL_SOURCE_REVIEWED`, never conflated with automated acquisition. Only after all required signatures may it become `APPROVED_FOR_USE`.

### Protected approval events and log checkpoint

Use one canonical, versioned event encoding: UTF-8 JSON with sorted keys, compact separators, Unicode preserved, and decimals represented as normalized strings. Each event includes schema version, monotonically increasing sequence, event type, UTC timestamp, reviewer key ID(s), subject/source IDs, exact source SHA-256, canonical normalized-record SHA-256 when applicable, symbol and ISIN/instrument identity when applicable, prior event hash, and signature(s). The reviewer signature covers the complete canonical event payload including the predecessor hash. Event hash is SHA-256 over the canonical signed event.

Events are append-only: `SOURCE_ACQUIRED`, `SOURCE_STAGED`, `SOURCE_REVIEWED`, `SOURCE_APPROVED`, `ACTION_PROPOSED`, `ACTION_APPROVED`, `IDENTITY_APPROVED`, `COVERAGE_APPROVED`, `APPROVAL_REVOKED`, `RECORD_SUPERSEDED`, `KEY_REVOKED`, and trust-registry changes. A correction or revocation appends a new signed event; it never edits the old one.

The trust service verifies the full sequence and signatures before every use. It also compares the log's head sequence/hash to a checkpoint held outside the paper-data directory in a separately ACL-protected Windows service/OS credential store. The checkpoint itself is authenticated by a non-exportable service key and includes a monotonically increasing sequence, head hash, and UTC update time. The data importer has no permission to write this store. A second signed checkpoint export to an independently administered/offline location is recommended for recovery and periodic audit.

If the checkpoint is absent, behind/ahead, or inconsistent, if the log has a gap, or if a signature/previous hash fails, the entire trust-dependent workflow fails closed. Startup must not recreate an anchor from the current log. A crash between log append and checkpoint update leaves an unanchored tail and blocks trust until a documented root-authorized recovery appends a new recovery event and checkpoint. Truncation/replacement is detected by disagreement with the external head. Restoring from backup requires matching the protected checkpoint or an offline-root-signed recovery manifest.

### Reviewer authorization, revocation, and approval roles

At approval verification, the reviewer key must be enrolled for the event scope and valid at the signed UTC event time. Unknown, not-yet-valid, expired-at-signing-time, revoked, or superseded keys are rejected. Key revocation is effective immediately for current use; by default all approvals signed by that key become unusable until independently re-approved. A root-signed registry event records revocation. Key rotation requires root authorization and overlap/recovery records; recovery of a lost root requires the documented offline backup ceremony and cannot be inferred from local files.

The reviewer identity is derived from the signing key registry. APIs and CLI commands do not accept a free-form reviewer name as identity. The source submitter/acquirer cannot approve their own source. Action proposer and approver must be distinct. High-impact adjustment-affecting actions and any exception that cannot be byte-compared require two distinct authorized reviewers. The initial conservative policy requires two approvals for split, bonus, dividend, rights, merger, demerger, symbol/ISIN mapping changes, and no-action coverage. Complex actions remain blocked from automatic adjustment even after review until an explicit supported treatment exists.

### Corporate-action evidence and normalized terms

Add a source-document record separate from a normalized action record. The evidence object stores the immutable original document hash and source receipt/review state. A proposal stores its schema version, action ID, symbol, ISIN/security identity, type, announcement date, public timestamp/timezone if present, ex-date, terms, verified previous close where needed, and source document hash. Its canonical normalized-action hash is signed by the required reviewers. `approved_actions()` returns only records whose document source, event chain/checkpoint, signatures, key scopes/status, normalized terms hash, and current revocation state all verify.

An action edit creates a superseding proposal and signatures; changing one term invalidates the old signature binding. Duplicate or conflicting symbol/security/action/ex-date events block the affected history pending review. The original document remains immutable and accessible for audit.

No-action coverage is a positive, source-backed assertion over an explicit symbol and date interval, not an inference from an empty action registry. It requires an official source shown to cover the requested interval and two authorized reviewers. The Phase 4.1 files do not currently establish an official corporate-action feed schema or complete historical source. Therefore corporate-action approval and no-action coverage remain disabled until a real NSE source format and interval completeness can be documented and inspected.

Rights, mergers, demergers, symbol/ISIN changes, and `OTHER` are recorded as review-required events, not adjusted automatically. Split/bonus quantity and per-share transformations and the existing dividend formula remain pure mathematical transformations; only the verified action loader can pass approved terms into the production adapter. Raw OHLCV remains immutable. Missing or unapproved action coverage blocks signal eligibility.

## 4. Trust verification path for critical consumers

1. `ingest.py` parses only bytes obtained from the trusted source resolver or bytes in the manual staging state after signed review. Parser APIs may still parse arbitrary sample files for offline validation, but parse success alone never produces trusted records.
2. `storage.py` separates `stage_source`, service-created acquisition receipts, archive verification, and signed approval verification. The old caller-controlled `approve_official_source(metadata, url, reviewer)` path is removed or retained only as a hard-failing compatibility shim. `has_official_source_review()` becomes a verifier over signed anchored events, not a JSON string search.
3. `action_registry.py` writes proposals only through the event service; action approval requires the signed source and exact terms hash. Coverage is disabled without verified source completeness. Identity approvals bind exact session, symbol, ISIN, instrument ID, source hash, and reviewer signatures.
4. `provenance.py` re-verifies the protected checkpoint, complete event chain, archived source bytes, source state, parser result, identity proof, session calendar, action coverage and current revocations on each eligibility decision. Existing 252-session and latest-verified-session gates remain mandatory.
5. `adjusted_history.py` and `strategy_adapter.py` call the same central verifier and accept no caller-supplied trust object. A verified raw-bar result is separate from an approved-action result. No Yahoo history is admitted or joined.
6. The pure `apply_as_of_adjustments()` math helper is not itself an authorization boundary. Production entry points must only call it with the result of the verified action loader. Tests may supply explicitly synthetic actions to validate arithmetic, with no eligibility granted.

All unknown states, missing archives, missing originals, parser mismatches, missing anchors, invalid signatures, invalid reviewer status, incomplete action coverage, and integrity errors produce rejection with a reason. No fallback to Yahoo or unsigned/manual approval exists.

## 5. Planned modules and changes

Implementation will be limited to the paper-trading data foundation:

- Add `trust_policy.py`: exact domain/path allowlists, source types, roles, action approval policy, and trust-state definitions.
- Add `source_acquisition.py`: controlled HTTPS clients, redirect checks, response receipts, exact-byte archival.
- Add `manual_staging.py`: explicit unverified local staging and signed review workflow.
- Add `trust_crypto.py`: canonicalization, public-key signature verification, signature creation through protected key handles, trust registry verification.
- Add `trust_log.py`: append-only signed event chain, protected checkpoint interface, revocation/supersession and recovery verification.
- Refactor `storage.py`, `cli.py`, `ingest.py`, `provenance.py`, `action_registry.py`, `adjusted_history.py`, and `strategy_adapter.py` to use this trust path and fail closed.
- Extend `corporate_actions.py` only where required to bind canonical action terms and trusted approval results; preserve the existing adjustment formulas and as-of timing behavior.
- Add an explicit pinned crypto dependency file for the supported public-key implementation. Production startup remains disabled until the dependency, protected Windows trust service/store, reviewer registry, and external checkpoint are provisioned.
- Add `tests/test_phase_4_1_3_1.py` and retain all nine test cases and security assertions in `tests/test_phase_4_1_3.py`. Existing Phase 4.1.2 API tests may need test-harness adaptation to use isolated temporary signing keys/checkpoints; assertions must not be weakened.
- Add `PHASE_4_1_3_1_REMEDIATION.md` documenting attack reproductions, trust setup, key lifecycle, validation evidence, and limitations.

No strategy, historical backtest, historical research dataset, baseline report, or archived source bytes are in the implementation scope.

## 6. Acceptance and test design

The three existing critical attacks must fail at the correct boundary: arbitrary bytes plus an NSE-looking URL cannot acquire a signed receipt; a handwritten or modified JSONL record cannot pass the signature/checkpoint verifier; invented action terms cannot reach `approved_actions()` or the strategy adapter.

`test_phase_4_1_3_1.py` will cover the 20 requested attacks: (1) arbitrary bytes/legitimate NSE URL, (2) fabricated response metadata, (3) untrusted redirect, (4) forged reviewer ID, (5) unauthorized private key, (6) altered signature, (7) modified archived bytes, (8) hand-written event, (9) truncation, (10) whole-log replacement, (11) revoked key, (12) invented action CSV, (13) modified approved terms, (14) reused signature/different archive, (15) different ISIN, (16) duplicate/conflicting actions, (17) revoked approval, (18) missing original, (19) missing external checkpoint, and (20) self-approval. Network behavior is tested with offline mock transports; fixtures and test-only ephemeral keys are explicitly synthetic. Production verification must not expose a caller-selectable test trust backend.

Compatibility suites remain required: Phase 4.1.2, all Phase 4.1.3 cases, new Phase 4.1.3.1 cases, strategy, backtest, walk-forward, and full repository. The two previously known repository failures must remain documented and untouched.

### Deployment gate

Tests can validate signature logic using ephemeral test keys, but passing tests cannot create a production trust root. Before any source becomes eligible, an operator must provision the protected service and checkpoint, enroll reviewer public keys through the offline root ceremony, confirm service ACLs, and import/review real source files. If the trust service, key storage, or anchor cannot be provisioned, official and manual trusted-import workflows stay disabled. No historical readiness or Phase 4.2 readiness is implied by this design.

## 7. Key rotation, revocation, and recovery procedures

1. **Enrollment:** offline root administrator verifies identity and key fingerprints out-of-band, signs a scoped registry enrollment, and installs the signed registry in the protected trust service. No default identity or self-enrollment.
2. **Routine rotation:** enroll replacement key with a bounded overlap; verify it with test signatures; append root-signed rotation event; update protected registry/checkpoint; revoke the old key after overlap. Old signatures remain auditable; active approvals are reevaluated under revocation policy.
3. **Compromise:** immediately append root-authorized key revocation through the trust service, anchor it, mark all affected approvals unusable, and require new independent reviews under different keys. If the service is unavailable, eligibility remains disabled until recovery.
4. **Lost key:** do not recover from a local JSON backup. Use the separately stored offline root recovery key and two-person ceremony to enroll replacement keys; retain the old key ID as revoked.
5. **Log/checkpoint restore:** restore a matching log/checkpoint pair from protected backups. Any sequence/head mismatch blocks reads. A root-signed recovery event and new checkpoint are mandatory; never accept a freshly generated checkpoint based solely on current log contents.

## 8. Implementation limitations known before coding

- Current environment lacks `cryptography`, `nacl`, `keyring`, and `win32crypt`. Implementation must declare and require a maintained crypto dependency; package installation is not presumed.
- No protected reviewer key registry, service identity, external checkpoint, or human reviewer provisioning currently exists. These are deployment prerequisites and cannot be fabricated in repository files.
- HTTPS provides authenticated transport under the host PKI but not an NSE-signed artifact. The system will label this limitation explicitly.
- Official corporate-action source format and complete no-action coverage have not yet been established from an actual source file. Corporate-action eligibility must remain disabled until that evidence exists.
- The current project contains only one official stock session per symbol and 246 NIFTY sessions. Even a correct trust implementation will not make the dataset satisfy 252-session readiness.

**Design decision:** implement cryptographic and verification paths only with a protected trust backend; keep trust-dependent imports and approvals fail-closed until production provisioning and official corporate-action source verification are complete. No insecure local-file fallback is acceptable.
