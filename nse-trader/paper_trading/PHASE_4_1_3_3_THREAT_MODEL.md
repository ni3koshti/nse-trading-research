# Phase 4.1.3.3 â€” Trust Infrastructure Threat Model

**Status:** Audit evidence for the current Phase 4.1.3.2 implementation; not a security approval or a production deployment guide.

## Assets

- Authenticity and integrity of raw NSE source bytes and imported index history.
- Correct symbol/security identity and exact corporate-action terms.
- Reviewer authorization, expiry and revocation state.
- Approval history, including revocations and corrections.
- Offline root and reviewer private keys and their passphrases.
- The root fingerprint pinned independently of the repository and paper-data files.

## Principals and trust boundaries

| Principal or component | Intended authority | Verified status |
|---|---|---|
| Data importer | Stage/archive source bytes and create a proposal | Imports alone do not establish signed approval. Source archive hashes are recalculated. |
| Source reviewer | Sign approved source or index records | Ed25519 role is checked against the root-signed registry. Human identity and independence are not established by code. |
| Security identity reviewer | Approve symbol/ISIN/instrument mapping | Exact identity fields are signed. Corporate-action approvals currently bind symbol only. |
| Corporate-action reviewers | Jointly sign normalized terms and coverage | Two distinct reviewer IDs are required; duplicate public keys are accepted, so this is not yet two-person control. |
| Administrator | Review revocation events and manage reviewer registry | A reviewer with administrator role can sign event revocations; only the root private key changes reviewer registration/revocation registry. |
| Offline root custodian | Bootstrap root, register/revoke reviewers and checkpoint events | Root signature and matching public key are checked. Secure custody, backup and identity separation are not technically verified. |
| Import/strategy process | Consume only active checkpointed approvals | Production verifiers use fixed ProgramData trust root and HKLM fingerprint. Production provisioning has not occurred. |
| Windows ordinary user | May write allowed local paths | `C:\ProgramData` is observed to grant `BUILTIN\Users` inherited `Write`; target trust-directory DACL does not yet exist. |
| Windows administrator | Can change local trust files and registry | This principal can alter the trust root pin and local files; no remote witness exists to constrain it. |

## Data flow

1. The importer archives the exact source bytes under a content hash and records metadata. Verification re-hashes the archived file.
2. A reviewer signs a canonical event payload containing source hash, source ID/classification, optional security ID, details, schema and approval timestamp.
3. The trust service verifies role, key, signature, event sequence and prior hash before appending.
4. The offline root signs a checkpoint. Only events matching the stored checkpoint are active.
5. `provenance.py`, `storage.py` and `action_registry.py` require active signed events and recheck source/terms bindings.

The current checkpoint is an independently signed file relative to the market-data directory, but it is not an independent witness against rollback of the local trust directory. It shares a local administrative boundary with the reviewer registry and root public-key file.

## Attacker capabilities considered

### Data-file attacker

Can edit an imported CSV, source metadata, or approval log but cannot access reviewer/root signing keys or alter the checkpoint. Re-hashing, signature verification and the current checkpoint detect these changes. TEST cases reject tampered payloads, source hashes, signatures, current checkpoints and log-only truncation/replacement.

### Local ordinary user

Can read/write locations allowed by Windows ACLs. The future trust directory is absent. The observed parent `C:\ProgramData` gives Users inherited write rights; because the bootstrap code does not replace the inherited DACL, initialization may expose trust files to ordinary users. Under that condition a user who saves an earlier checkpoint/registry/log can restore all three and reactivate a revoked approval. The target ACL must be explicitly created and verified before any key provisioning.

### Compromised reviewer

Can sign for the reviewer ID whose private key they hold. A current revoked reviewerâ€™s events are inactive under the current registry. An expired key can nevertheless sign an old-dated payload that is accepted as current because the verifier has no trusted signing-time evidence. Distinct reviewer IDs are not guaranteed to be different humans or keys.

### Local administrator

Can replace local trust files and, on a normally administered machine, may modify the HKLM pin. The code provides no remote or hardware-rooted witness. This threat cannot be excluded by the current local-only design. A remote witness under separate administrative control is required to make rollback evidence survive a full local administrator restore.

### Malformed-input attacker

Can provide duplicate-key JSON, unsupported schemas, Unicode variants or Python mappings with colliding converted keys. Event signatures protect canonicalized object values, but JSON parsing does not reject duplicate keys; mapping key coercion is non-injective; and root registry/checkpoint schema versions are not validated. These are documented in F-05, F-06 and F-09 of the audit.

## Verified protections

- PyCA Ed25519 is used; no cryptographic primitive is implemented manually.
- Raw public-key and signature byte lengths are checked; malformed base64 and wrong keys are rejected.
- Reviewer role and validity interval are checked against a root-signed reviewer registry.
- Event signatures cover the canonical payload, including source SHA-256, source ID, classification, identity, event type, sequence, prior hash, details and timestamp.
- Active events must match a root-signed checkpoint; log-only edits and truncation are rejected.
- Source bytes are content-addressed and re-hashed.
- Action approval terms hash and archived source hash are checked; action/coverage approval requires two distinct IDs.
- The trust CLI prompts for passphrases and does not put passphrases in command-line arguments.

## Assumptions and unverified protections

- `HKLM\SOFTWARE\NSEPaperTrust` does not exist in this environment. Its effective DACL and the `RootFingerprint` value permissions have not been inspected on a provisioned target. `HKLM\SOFTWARE` currently shows Users `ReadKey`, but that does not prove the future subkey's final ACL.
- `C:\ProgramData\NSEPaperTrust` does not exist. Its final ACL has not been inspected; the parent grants Users inherited write rights.
- Root/reviewer private key DACLs are not applied or verified. Keys are encrypted PEM files, not DPAPI/CNG/TPM/HSM objects.
- No remote append-only witness, timestamp authority, trusted system clock, or external restore monitor is connected.
- Reviewer legal identity, human separation, key ceremony, and source factual review are organizational controls, not cryptographic facts.
- Unicode text is signed by code-point sequence without normalization. Security IDs should remain restricted to a documented ASCII format.
- Root key rotation and disaster recovery have descriptive notes but no audited executable procedure.
- No official historical corpus or production corporate-action coverage is enabled by these tests.

## Required trust assumptions before reconsideration

1. Create a dedicated trust directory with a tested restrictive ACL and confirm a standard non-admin account cannot create, modify, rename or delete its contents.
2. Establish an independently controlled monotonic checkpoint witness that records both checkpoint sequence/head and reviewer-registry revision/hash. Replay and restore tests must fail after advancing the witness.
3. Define a trusted approval-time receipt and expiry policy; caller-supplied timestamps cannot prove when an offline signature was made.
4. Establish separate reviewer identities and key custody for two-person approvals, with unique public keys and documented enrollment approval.
5. Require authenticated submitter identity and block self-review.
6. Reject duplicate JSON keys, non-string/colliding canonical keys, and unsupported root-document schemas.
7. Bind corporate actions to the verified ISIN/instrument identity effective on the action date.
8. Re-audit Windows ACLs, root rotation/recovery and interrupted checkpoint recovery on the actual configured target.

Until these conditions are met and the expected-failure tests become ordinary passing rejection tests, the trust service is unsuitable for production data imports or signal eligibility.
