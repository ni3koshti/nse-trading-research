# Phase 4.1.3.2 Security Design

## Scope and status

This package authenticates review assertions about immutable source files, security identities, index data, corporate-action documents and normalized terms. It is a data-trust layer only. It does not execute trades, maintain a paper portfolio, schedule imports, contact a broker, or prove that a reviewer’s factual assertion is true. No production root, reviewers, or production market history were provisioned as part of this implementation.

## Cryptographic records

`trust.py` uses PyCA `cryptography` Ed25519. Public keys are raw 32-byte values; signatures are base64-encoded 64-byte values; private keys use encrypted PKCS#8 PEM. Signed JSON is canonical UTF-8 JSON: recursively normalized values, sorted keys, compact separators, Unicode preserved, and non-finite numbers rejected. Signed event schema version 1 includes environment, sequence, prior hash, event type, exact source ID and SHA-256, classification, security identity, details, and UTC approval timestamp. Event types select explicit reviewer roles; action and coverage approvals require two distinct authorized reviewers.

## Root, reviewer registry, and checkpoint

Production files are fixed at `C:\ProgramData\NSEPaperTrust`. The encrypted root private key is supplied separately by the operator and must be kept offline. Production verification additionally reads an independently pinned root fingerprint from `HKLM\SOFTWARE\NSEPaperTrust\RootFingerprint`. The root public key is in the trust store; its fingerprint must be compared to a separately communicated value before the administrator writes the HKLM pin. Production verification does not accept the trust-store fingerprint file as its pin. Test trust stores use `TEST` environment keys and local pins and are rejected by production verification.

The root-signed reviewer registry contains each reviewer’s key, roles, registration and expiry timestamps, revocation timestamp, registry revision and registration/revocation history. Only a root-key holder can change it. Reviewer signing keys cannot register themselves. An approval made after expiry or revocation is rejected; revoking a reviewer also makes that reviewer’s prior approvals inactive under the current conservative policy.

Approval events form a JSONL SHA-256-linked sequence. A root-signed checkpoint binds the event count and head hash and is stored outside the ordinary paper-data directory. New events are not active until the offline root checkpoints them. Missing checkpoints are errors; verification never recreates them silently. Truncation, alteration, and whole-log replacement fail against the checkpoint.

## Corporate-action timing and correction

Signatures bind to the exact archived source hash and normalized terms hash. Reviewer approval time is UTC and must fall within the reviewer’s registered period. Upstream adjustment code must also apply its public-availability rule: an action is unavailable to a signal unless the verified public announcement timestamp precedes the signal session close. If an authoritative timestamp is missing or ambiguous, use the next session after the verified publication date as the earliest available session. The trust assertion does not establish announcement timestamp truth; reviewers must include the official reference and the recorded announcement fields in signed details. A correction is a new approval over corrected terms plus an administrator-signed `APPROVAL_REVOKED` event referencing the previous event hash. Existing event bytes are not rewritten.

## Threat model and trust assumptions

The implementation detects a data-only attacker who can edit source metadata, event log, local reviewer registry, or checkpoint files but lacks reviewer/root private keys and cannot alter the independent Windows HKLM fingerprint. It does not protect against a machine administrator who can replace both ProgramData and the HKLM pin, install code, read keys while unlocked, or falsify the operating system clock. A locally held machine and local HKLM are not an independent remote witness. Therefore this is tamper-evident relative to the independently pinned fingerprint, not an absolute or production-grade tamper-proof ledger. For stronger evidence, export each checkpoint fingerprint to an independently controlled offline medium or separate managed system; that external witness is not automated here.

NTFS ACLs, DPAPI/CNG, TPM or HSM storage, and hardware-backed keys are not implemented or verified. Apply least-privilege ACLs to ProgramData and offline key media operationally; do not describe this implementation as OS-protected or hardware-backed.

## Key lifecycle

Generate the root once with the explicit `init-root` command, using a long unique passphrase and a private-key path outside the repository and market-data tree. Independently compare the printed SHA-256 fingerprint out of band, then pin it in HKLM using an administrator-controlled procedure. Store encrypted root backups on two separately controlled offline media. Test recovery using a copy in an isolated test environment; never initialize a replacement root to recover from a missing key. A missing or unknown root is a hard stop.

Generate reviewer keys separately. Register public keys and least-privilege roles through the root-signed registry. Keep reviewer private keys with their named reviewers; never put them in repository, paper-data or import paths. Expire and revoke keys when no longer needed. Rotation means registering a new reviewer ID/key, independently verifying it, then revoking the old ID; do not replace a public key under an existing ID. Root rotation requires a separately reviewed migration: cross-sign the new root fingerprint with the old root, communicate it out of band, update the independent HKLM pin, verify the new registry/checkpoint, and retain old verification material for historical audit. Automated root rotation/recovery is not implemented.

## Operational limitation

Trust approval proves that keys in the pinned registry signed a specific byte hash and payload. It does not by itself prove that a URL, NSE publisher, announcement timestamp, security mapping, or corporate-action interpretation is authentic. The source-review process must independently inspect official source evidence. No actual official source records or corporate-action coverage are included here, so data eligibility remains blocked until separately verified records are imported and approved.
