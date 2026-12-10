# Phase 4.1.3.4 Remediation Plan

**Status:** Plan completed before implementation. This document maps the Phase 4.1.3.3 findings to code changes, proof obligations, tests, and infrastructure limits. It does not claim an external witness or production ACL is provisioned.

## Implementation boundary

Implement fail-closed client-side verification and safe Windows provisioning tooling. Define a real HTTPS witness protocol for an independently administered remote append-only service. Do not substitute a local file or an in-memory test double for that service. Offline tests may use an explicitly named fake protocol peer to test request/response validation only; they do not establish remote protection. No production endpoint, credentials, keys, ACLs, or historical records will be provisioned by this work.

An actual external service is not configured in the repository, and no service URL, client credential, signing-key pin, or separate administrator has been supplied. Therefore deployed rollback and timestamp guarantees remain conditional until the protocol is connected to an independently operated service and tested there.

## Finding-to-remediation map

| Audit finding | Root cause and affected code | Required property and proposed fix | Positive test | Negative test |
|---|---|---|---|---|
| F-01 full local rollback; ProgramData write inheritance | `trust.py` local `checkpoint.json`/`reviewers.json`; `_verify_log`, `_write_checkpoint`, `checkpoint_approval_log`; `trust_cli.py` bootstrap | Witness is authoritative for monotonic sequence/head, previous checkpoint hash, append-only event hash and trusted receipt time. Require authenticated HTTPS submission, signed response, conflict rejection and online state verification before approvals. Fail closed on outage. Add explicit Windows DACL bootstrap and verification; reject unsafe/reparse trust paths. | Fresh valid append gets signed witness receipt and remains valid after restart. | Restore log/checkpoint/registry together; delete revocation; old/conflicting head; witness outage; unsafe ACL; reparse point; missing or altered remote pin. |
| F-02 backdated approvals | Caller timestamp in `_make_event_payload`, `_reviewer`, `_append_event`, `append_signed_approval` | Treat reviewer timestamp as an untrusted claim. Require witness-signed receipt over exact signed-approval hash; evaluate expiry/revocation at trusted `received_at_utc`. Never accept missing, stale, reused or invalid receipts. Define clock-skew policy at witness; client does not trust local clock. | Valid non-expired reviewer event with fresh receipt is accepted. | Expired/revoked key backdate, timestamp replay across another payload, receipt tamper, missing receipt, witness unavailable. |
| F-03 duplicate reviewer keys | `register_reviewer`, `_reviewer`, role checks in `trust.py` | Store global and historical key fingerprints in root-signed registry history; reject duplicate or previously revoked fingerprints across IDs; validate uniqueness when loading registry and verifying every multi-person event. Require two distinct IDs and key fingerprints signing identical payload bytes. | Two authorized distinct keys approve the same action payload. | Same/duplicate/revoked key under another ID; two IDs sharing a key; altered second-signature payload. Human separation remains organizational and will be documented. |
| F-04 missing authenticated submitter | Optional `details.submitted_by` check in `_append_event`; source/action APIs | Require authenticated submitter principal and bind it into the signed payload; reject absent identity and any reviewer matching the submitter. Do not accept a free-text name as proof; define an authenticated operator identity input boundary. | Distinct authenticated submitter and reviewer accepted. | Missing submitter or same principal signs as reviewer. |
| F-05 duplicate JSON/canonical key ambiguity | `canonical_bytes`; JSON loads in trust/storage/CLI | Reject duplicate object keys at every signed JSON boundary. Require string object keys, reject collisions, normalize metadata text to NFC or reject non-NFC. Preserve a versioned canonical format. | Same logical mapping yields stable canonical bytes and signed approval verifies. | Duplicate keys, mixed-type key collision, normalization collision, malformed canonical records. |
| F-06 unsupported root registry schema | `_verify_root_envelope`, `_load_context` | Check exact supported schema versions for root registry and checkpoint in addition to event schema; unknown versions fail closed. | Current schema registry/checkpoint loads. | Root-signed unsupported schema is rejected. |
| F-07 action approval lacks ISIN/instrument identity | `CorporateAction`, `approve_action`, `approved_actions`, action term hashing | Add required ISIN, symbol and instrument ID where available to normalized action record, approval payload and exact term hash. Verify a valid identity approval covering the action’s applicable date and match the archived source. | Correct action tied to approved identity returns. | ISIN, symbol, instrument ID, terms, ex-date, source or event substitution. |
| F-08 local key storage/root lifecycle | `trust_cli.py`, key generation/loading, bootstrap | Add reparse/path checks and explicit ACL inspect/create tooling for ProgramData trust storage and HKLM trust anchor. Verify ACLs before sensitive operations. Document offline root, backup, rotation and recovery. No production provisioning is executed; actual ACL verification remains a deployment gate. | Test-only safe ACL policy accepted by the verifier in supported Windows path tests. | Ordinary Users write grant, unexpected owner/ACE, reparse path, missing/modified pin, unsafe existing directory. |
| F-09 Unicode normalization | `canonical_bytes` and signed free-text metadata | Define NFC normalization and reject collisions for signed text, while preserving source-file bytes exactly. Require security identifiers in documented ASCII formats. | NFC text produces the documented stable canonical form. | NFD/confusable or normalization-collision input is rejected or canonicalized exactly as specified. |

## Remote witness protocol

Implement a client contract, not a pretend server. The independently operated service must provide:

1. Authenticated TLS submission and state-query endpoints; server certificate validation and a separately pinned Ed25519 witness public key.
2. An append operation that validates the expected sequence and previous head, rejects stale/conflicting histories, and records each accepted envelope in append-only storage with retention/immutable-write controls.
3. A receipt signed by the witness key covering the exact reviewer-signed payload/signature hash, sequence, prior witness head, and trusted `received_at_utc`.
4. An authoritative current-state response signed by the witness key. Local verification must compare every local event receipt and final head to that state. Any restore, missing revocation, fork, mismatch, or outage blocks approval eligibility.
5. Separate witness-service administrators and credentials from the trading machine. Maintain an operational recovery procedure for pending submissions: query authoritative head, idempotently retry the same exact signed hash, reconcile receipts, and never skip or locally invent a sequence.

Use an environment-configured HTTPS adapter with no local fallback. Tests can validate the protocol using a clearly named test fake, but reports must say that only a live independently administered endpoint proves the external property. No backend service or cloud account is supplied, so no provider is silently selected or provisioned.

## Trusted time and expiry

Reviewer signatures continue to cover the exact approval payload. A separate remote receipt covers the hash of that payload plus all reviewer signatures and provides the time used for authorization. `approved_at_utc` becomes a non-authoritative display claim (or is removed); authorization is evaluated at `received_at_utc`. A receipt cannot be reused because its signed hash and witness sequence bind it to one exact event. A timestamp outage blocks approval. Clock skew is handled by trusting the witness clock only; the operator host clock is diagnostic and never authorization evidence.

## Windows storage plan

Provide but do not run an elevated PowerShell provisioning script for `C:\ProgramData\NSEPaperTrust` and `HKLM\SOFTWARE\NSEPaperTrust`. The script must disable inherited broad write ACEs and grant only SYSTEM, Administrators and an explicitly supplied service SID the least necessary rights. The application must inspect canonical paths, reject junctions/symlinks and reject unexpected write grants to BUILTIN\Users, Authenticated Users, Everyone or unapproved principals before using root/checkpoint/registry material. Pin and verify the witness public key alongside the root fingerprint. Report actual target ACL status as unverified until provisioned and checked on this host.

## Sequencing and verification

1. This plan is complete before any code change.
2. Add the witness protocol, signed receipt verification, remote-state gate, trusted-time check, registry key-fingerprint history, identity-bound action schema, canonical JSON rejection, and Windows safety checks/tooling.
3. Add `tests/test_phase_4_1_3_4.py`; keep explicit positive tests. Local fake-witness tests prove protocol validation only and are not presented as independent infrastructure evidence.
4. Update security design and remediation records with evidence, expected conditional dependencies, and no unsupported security claims.
5. Run all Phase 4.1 trust tests, strategy/backtest/walk-forward tests and full repository tests. Preserve known unrelated failures; do not edit strategies, baseline results or market data.

## Acceptance gate

Code can receive at most a **conditional pass** before a real witness is deployed, separate credentials are configured, and actual Windows DACLs are verified. Production trust provisioning and data eligibility remain blocked until independent tests prove full rollback rejection, timestamp and expiry enforcement, two distinct keys, authenticated submitter separation, safe ACLs, and action identity binding against the live service and host. No production keys or market data are to be provisioned in this phase.
