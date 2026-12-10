# Phase 4.1.3.4 Security Design

## Status and trust boundary

This is a client-side remediation design with fail-closed production gates. It does not provide a deployed independent witness. The repository contains no witness server, witness URL, witness signing key, mTLS credentials, separate witness administrator, or verified Windows trust-store DACL. The protocol client and its offline tests therefore do not prove independent rollback resistance or trusted time in operation.

The trust boundary is the authenticated NSE source file, immutable archive and SHA-256 verification, the root-signed reviewer registry, signed append-only approval events, independently signed witness responses, and verified local Windows ACLs. A local file, host clock, Yahoo data, caller-provided `verified` flag, or source URL alone never establishes trust. Production signal eligibility remains unavailable until the external and Windows deployment gates pass.

## Witness protocol and timestamp semantics

`witness.py` implements a TLS HTTPS client with ordinary certificate validation, pinned Ed25519 response verification, required mutual TLS client authentication for production-configured clients, bounded responses, strict JSON parsing, and no local fallback. The protocol endpoints are:

| Method and path | Purpose | Required signed result |
|---|---|---|
| `POST /v1/bootstrap` | Establish the root fingerprint, initial reviewer registry and sequence-zero checkpoint | bootstrap receipt and checkpoint receipt |
| `GET /v1/state` | Fetch the authoritative event, checkpoint and registry heads | signed sequences, hashes, registry revision and root fingerprint |
| `POST /v1/events` | Append exact reviewer-signed event envelope | receipt bound to SHA-256 of canonical event plus signatures, sequence, prior hash and `received_at_utc` |
| `POST /v1/checkpoints` | Advance root-signed checkpoint | receipt bound to checkpoint envelope hash, sequence, head and previous checkpoint hash |
| `POST /v1/registry` | Advance root-signed reviewer registry | receipt bound to expected old revision/hash and new revision/hash |
| `GET /v1/events/{sequence}` | Retrieve a historical event receipt for recovery | signed receipt |

The service must enforce monotonic sequence and compare-and-swap previous heads, reject same-sequence forks and old checkpoint submissions, and persist events/checkpoints/registry history with append-only retention or immutable-write controls. It must be administered separately from the trading host. Those are server obligations and have not been verified here.

Reviewer **signing time** is not asserted by this client. `approved_at_utc` is a signed display/context field only. The witness **submission/receipt time** is the trusted time source and is verified as UTC and bound to the exact approval digest. Production log verification validates reviewer registration, expiry and revocation against `received_at_utc`; it also rejects receipt replay against a different event. A local system clock is not used to authorize an approval. Witness outage or invalid evidence blocks production access. Clock skew is handled by trusting the witness clock; host clock is diagnostic only.

The deployed service must bind authorization to its authoritative receipt time and must not issue a second receipt for another event hash or sequence. No live service exists to validate that behavior. Because the client currently receives the committed event receipt before it evaluates the reviewer authorization timestamp, the service deployment must validate event structure and maintain a recoverable append protocol; a key expired at receipt time can otherwise consume a remote sequence and require operator reconciliation. Never repair this by editing local sequence state. Query the authoritative witness, obtain the event and receipt for the sequence, reconcile the exact local envelope, and resume only when heads agree. If a request outcome is unknown, retry the exact same envelope idempotently; do not create a new event or skip a sequence.

Checkpoint advancement writes local `checkpoint.json` only after validating the signed witness receipt and refreshed state. Interrupted operations fail closed. Recovery must preserve the remote head as authoritative. A full local restore, deleted revocation, changed registry, local checkpoint rollback, or fork is expected to disagree with witness state and block verification once a real service is connected.

## Reviewer authorization and human separation

The root-signed registry stores active reviewer public keys, role, registration/expiry/revocation timestamps, operator SID and SHA-256 fingerprint history. Loading the registry and appending an event reject duplicate active fingerprints; registration rejects any fingerprint present in history, including revoked keys. Two-person action/coverage events require the configured number of distinct reviewer IDs and distinct public-key fingerprints, with both signatures over identical canonical payload bytes. Approval payloads bind source ID/hash/classification, security identity, exact action terms and authenticated submitter SID. Production log verification rejects a signer whose registered operator SID equals the submitter SID.

Distinct keys do not prove distinct human operators. The organization must issue and control separate reviewer identities, map each to an individually controlled Windows principal, and perform periodic access review. Root signing remains a separate offline administrative control. Root rotation requires planned witness-side authorization and pin transition; it is not automatic and no rotation procedure has been exercised.

## Canonical JSON

`canonical.py` normalizes strings to Unicode NFC, rejects NFC key collisions, non-string mapping keys, non-finite numbers and duplicate exact or canonically equivalent JSON keys. Trust-bound JSON parsing uses this strict loader. Raw NSE source bytes are archived as received and are not normalized or rewritten.

## Windows trust storage

The required fixed paths are `C:\\ProgramData\\NSEPaperTrust` and `HKLM:\\SOFTWARE\\NSEPaperTrust`. Production loads verify an explicitly protected trust-directory DACL, file write ACEs, registry DACL, current operator SID and reparse-point status. The provisioning helper is `ops/Provision-NseTrustStorage.ps1`; it is supplied for review but was not run. It requires an already configured witness and refuses to adopt an existing directory or registry key. Root private keys are expected to be generated and retained offline; production bootstrap now imports the matching public key and checks its HKLM fingerprint rather than generating a replacement key.

Private-key file checks allow write access only to the owner, SYSTEM and Administrators. Root and reviewer signing paths invoke those checks for production payloads. The DACL on this machine has not been created or verified. Protecting against a local administrator is not claimed; an independently administered witness can detect local rollback only after it is actually deployed and validated.

## Corporate-action identity and adjustment

Pending action records now require an ISIN, positive NSE instrument ID and source-record ID. Approval binds symbol/ISIN/instrument ID, action type, announcement date, public announcement timestamp and timezone when available, ex-date, normalized terms hash, source archive SHA-256, source record ID and schema version. `approved_actions()` requires a separately verified security identity approval whose date interval covers the action ex-date and whose complete identity matches. As-of adjustment also checks action identity against the affected raw bars. A changed symbol, ISIN, instrument ID, terms, ex-date, source hash or source-record ID invalidates the approval path.

No price-gap factor is inferred. Split/bonus ratios and dividend formula remain as previously documented. Announcement timestamps after the NSE close cannot affect that session; date-only announcements are conservatively available beginning on a later session. Complex actions remain blocked pending manual review. Synthetic unit fixtures are explicitly synthetic and establish no real corporate-action record.

## Threat model limits

The code and offline tests cover canonical data, signature/digest binding, receipt replay, key uniqueness checks, source identity binding, trust-store fail-closed checks, and transformation arithmetic. Tests using generated keys or fake response data prove only local verifier behavior. They do not prove service durability, separate administration, timestamp accuracy, server-side replay prevention, Windows effective ACLs, root backup/rotation, or resistance to a compromised Windows administrator. No Phase 4.2 execution or order functionality is present.
