# Phase 4.1.3.3 â€” Independent Adversarial Security Audit

**Audit date:** 2026-12-08  
**Scope:** Read-only review of the Phase 4.1.3.2 trust implementation plus new isolated adversarial tests. No production trust keys, market data or paper-trading functionality were created. The trust engine was not changed during this audit.

## Final classification: FAIL

The Ed25519 signature checks and event-chain checks stop many direct edits. They do not provide rollback resistance for the full local trust state. Seven negative tests are recorded as expected failures because the current implementation permits the tested attack. In addition, Windows permissions on the future trust directory have not been set or verified; the observed parent permissions create a serious inheritance risk. The system is **not safe for production trust provisioning, official historical imports, or paper-trading eligibility**.

## Test outcome

`python -m unittest nse-trader.paper_trading.tests.test_phase_4_1_3_3 -v` ran 19 tests: 12 passed and 7 were reported as expected failures. The expected failures are demonstrations of unresolved behavior, not successful security controls:

| Test | Demonstrated result |
|---|---|
| `test_12_duplicate_json_keys_are_rejected` | Duplicate keys are accepted by the JSON parser. |
| `test_13_restore_old_log_checkpoint_and_registry_must_not_reactivate_approval` | Restoring a prior complete local snapshot reactivates the old approval. |
| `test_14_two_distinct_reviewer_ids_must_not_share_one_public_key` | The reviewer registry accepts the same key under two IDs. |
| `test_15_root_signed_but_unsupported_registry_schema_must_be_rejected` | A root-signed reviewer registry with an unknown schema version loads. |
| `test_17_expired_key_cannot_backdate_a_new_approval` | A key expired today can append an approval dated during its former validity and that approval verifies. |
| `test_18_canonical_mapping_rejects_non_string_or_colliding_keys` | Mapping keys are coerced to strings, allowing collisions. |
| `test_19_approval_requires_authenticated_distinct_submitter` | A source reviewer can approve an event when no authenticated submitter is present. |

The positive tests show that a registered TEST reviewer can sign a source event, two registered IDs can complete a two-signature action event, and a valid event survives reload. Tampered payload fields, incorrect signatures, wrong pins, modified checkpoints, and log-only truncation or replacement were rejected. These tests use temporary TEST keys and synthetic records only.

## Findings

### F-01 â€” Critical: the local checkpoint permits full rollback

**Attack:** Save a valid approval log, checkpoint and reviewer registry. After a later revocation, restore the earlier three files. Verification then accepts the earlier checkpointed approval again. The reproducer is `test_13_restore_old_log_checkpoint_and_registry_must_not_reactivate_approval`.

**Evidence:** `_load_context` authenticates the root fingerprint but reads `reviewers.json` and `checkpoint.json` from the same local trust directory. `_verify_log` compares the log to that checkpoint, so it detects a modified log relative to the current checkpoint but cannot know that the checkpoint itself is old. `_write_checkpoint` writes another local root-signed file; there is no separately stored monotonic checkpoint sequence/hash or remote witness. The root public-key pin does not change during this rollback.

**Windows ACL evidence:** `C:\ProgramData\NSEPaperTrust` does not exist, and no production registry trust key exists, so the target DACL has not been established. `C:\ProgramData` currently grants `BUILTIN\Users` `Write` with `ContainerInherit,ObjectInherit`; `trust_cli init-root` creates the trust directory there without applying a restrictive DACL. This is evidence of an ordinary-user write/rollback risk through inherited permissions, not a verified ACL for a trust directory that has not yet been created. `HKLM:\SOFTWARE` currently grants `BUILTIN\Users` `ReadKey`, but the `NSEPaperTrust` subkey is absent; its effective ACL is unverified.

**Impact:** An ordinary local user may be able to replace reviewer/checkpoint files with a saved prior snapshot after initialization, depending on the inherited target ACL. A machine administrator can modify both the local trust directory and HKLM pin and is outside the documented threat boundary. The checkpoint is tamper-evident against a log-only edit, not independently rollback-proof.

**Recommendation:** Before any trust provisioning, create the trust directory with an explicit, verified DACL granting write access only to the dedicated trust administrator and SYSTEM. Add a monotonic checkpoint anchor outside both the market-data and ProgramData trust directories, preferably an independently controlled remote append-only witness. Bind reviewer-registry revision/hash as well as event-log sequence/head. Recovery must reject any anchor rollback. Keep administrator compromise out of the guarantee unless the witness is outside that administratorâ€™s control.

**Remediation implemented:** No. This audit adds reproducer tests and documentation only.

### F-02 â€” High: reviewer expiry can be bypassed by backdating

**Attack:** A holder of an expired reviewer key signs a payload with `approved_at_utc` set before expiry. `_reviewer` checks that the supplied timestamp was within the registration interval, but does not establish when the signature was actually made. `append_signed_approval` accepts the supplied timestamp when rebuilding the draft; `_verified_event_for` does not test current expiry. Reproducer: `test_17_expired_key_cannot_backdate_a_new_approval`.

**Impact:** Expiry does not prove that a signature was created before expiry. Revocation is conservative for current registry state, but an expired, unrevoked key can still create a currently active approval using an old timestamp.

**Recommendation:** Bind a trusted receipt timestamp to the approved event at an append service, or use a trusted timestamp authority and reject approvals lacking it. Offline signing needs an explicit, auditable timestamp policy; a caller-provided timestamp alone is insufficient.

**Remediation implemented:** No.

### F-03 â€” High: two reviewer IDs can represent one signing key

**Attack:** Register one Ed25519 public key under two reviewer IDs and use the same private key for both signatures. The event meets the â€œtwo distinct reviewer IDsâ€ check. Reproducer: `test_14_two_distinct_reviewer_ids_must_not_share_one_public_key`.

**Impact:** The two-person control does not guarantee two independent signing keys. Even a uniqueness check cannot prove that two separate keys belong to two different people; one operator can generate and control both.

**Recommendation:** Reject duplicate public-key fingerprints in the registry. Require independent identity verification, separate key custody and approval of reviewer enrollment by a second administrator. State organizational independence as an operational control, not a cryptographic property.

**Remediation implemented:** No.

### F-04 â€” High: self-approval can bypass the optional submitter field

**Attack:** Submit an approval payload without `details.submitted_by`. `_append_event` rejects self-approval only when that optional field is present and equals the signer ID. The source approval API does not require an authenticated submitter. Reproducer: `test_19_approval_requires_authenticated_distinct_submitter`.

**Impact:** The code cannot establish that the reviewer is independent of the import submitter. An omitted string is treated as no self-approval conflict.

**Recommendation:** Record a submitter identity from an authenticated import workflow, require it in the signed payload, and require it to differ from each reviewer. Do not accept a caller-supplied display name as identity proof.

**Remediation implemented:** No.

### F-05 â€” Medium: duplicate JSON keys and canonical-key coercion are ambiguous

**Attack:** Standard `json.loads` uses last-key-wins behavior. The same JSON bytes can be interpreted differently by a first-key-wins or duplicate-rejecting parser, while this verifier canonicalizes only the resulting Python object. Reproducer: `test_12_duplicate_json_keys_are_rejected`. Separately, `canonical_bytes` converts arbitrary mapping keys to strings, so `{1: "a", "1": "b"}` collides after conversion; see `test_18_canonical_mapping_rejects_non_string_or_colliding_keys`.

**Impact:** The current Python verifier uses a consistent last-key-wins interpretation, so the duplicate-key case did not bypass its Ed25519 signature check in this test. It remains a signed-record ambiguity across tools and displays, and the mapping coercion is not an injective canonical encoding.

**Recommendation:** Reject duplicate JSON keys using an `object_pairs_hook` for every signed/root document and CLI payload. Require string mapping keys, reject normalization collisions, and define whether user-visible text must be NFC normalized. Preserve the exact canonicalization algorithm under a versioned schema.

**Remediation implemented:** No.

### F-06 â€” Medium: root-signed registry schema version is not checked

**Attack:** A correctly root-signed registry document with `schema_version: 999` is accepted by `_load_context`; the verifier checks only the environment after verifying the root signature. Reproducer: `test_15_root_signed_but_unsupported_registry_schema_must_be_rejected`.

**Impact:** This is not a signature forgery: the root signed the document. It is a fail-closed/version-compatibility defect that can make code interpret an unsupported registry shape using old rules. The event log itself does check schema version.

**Recommendation:** Validate exact supported schema versions for the root registry and checkpoint as well as event payloads; reject unknown fields or define a forward-compatibility policy.

**Remediation implemented:** No.

### F-07 â€” High: corporate-action approval does not bind an ISIN

**Attack:** Action event identity is `{"symbol": record["symbol"]}` and the `CorporateAction` record has no ISIN field. A symbol can be reused or its security identity can change over time; the action approval cannot distinguish the intended instrument through ISIN.

**Evidence:** `action_registry.py` computes a hash of all recorded terms, but those terms contain no ISIN. `approve_action` and `approved_actions` bind the event security identity to symbol only. Security-identity approvals elsewhere do include ISIN and instrument ID, but the action approval does not cross-reference that approved identity for the actionâ€™s effective date.

**Recommendation:** Include the verified ISIN/security identity and relevant effective-date identity record in normalized action terms and in the signed `security_id`. Reject an action when that identity is missing, ambiguous, or inconsistent with the official source.

**Remediation implemented:** No.

### F-08 â€” Medium: local signing key protections and root lifecycle are operational assumptions

**Attack:** `trust_cli` accepts private-key paths and `_private_key` follows the chosen path. Key generation encrypts PKCS#8 PEM but does not set or verify a restrictive Windows DACL, reject reparse points, or use DPAPI/CNG/TPM. Root rotation/recovery is described as a manual migration but no validated rotation command/procedure is implemented. Root fingerprint pinning also requires a manual out-of-band comparison.

**Impact:** A stolen passphrase/key file or an improperly protected key can authorize valid signatures. A lost root key has no automated recovery. The cryptography remains Ed25519; no hardware or OS-protected key claim is supported.

**Recommendation:** Before production, verify key-file ACLs on the actual key directory, add safe path/reparse-point checks, define two-person key custody and tested backups, and rehearse a cross-signed root rotation in an isolated environment. Keep root backup media offline.

**Remediation implemented:** No.

### F-09 â€” Medium: Unicode strings are not normalized

**Evidence:** `canonical_bytes` preserves Unicode code points without NFC normalization. The composed and decomposed spellings in `test_16_unicode_normalization_forms_have_distinct_signatures_today` produce different bytes. Current symbol and ISIN checks are mostly ASCII, limiting direct identifier impact, but arbitrary signed details may contain visually equivalent strings.

**Recommendation:** Either normalize all strings to NFC before signing and reject collisions, or constrain security identifiers to documented ASCII and explicitly treat free text as byte-exact. Do not normalize archived source bytes; only define canonical metadata encoding.

**Remediation implemented:** No.

## Attack coverage summary

| Attack class | Result |
|---|---|
| Modified payload/hash/source ID/event type/security identity | Rejected by signature verification. |
| Malformed signature/wrong public key/algorithm substitution | Rejected. |
| Unsupported event schema | Rejected by event log verifier. |
| Unsupported root registry schema | **Accepted; F-06.** |
| Wrong root fingerprint / replaced root public key | Rejected when the existing pin remains intact. |
| Missing production HKLM pin / registry access denied | Fails closed in code; no production trust key exists, so actual access-denied path was not exercised. |
| Test root used in production mode | Rejected in Phase 4.1.3.2 test. |
| Production root in TEST mode / multiple roots / root rotation | Not exercised against a provisioned production root; fixed path/pin is code-inspected only. Rotation is not implemented. |
| Log-only truncation, deletion, replacement; checkpoint edit | Rejected against the current local checkpoint. |
| Restore old log + checkpoint + reviewer registry | **Accepted; F-01.** |
| Reviewer role escalation/registry edit | Direct unsigned registry edit rejected; root-signed schema/rollback weaknesses remain. |
| Expired reviewer timestamp backdating | **Accepted; F-02.** |
| Revoked reviewer under the current registry | Inactive; rollback of the registry/log/checkpoint restores the old state (F-01). |
| Two reviewer IDs, same key | **Accepted; F-03.** Human independence is not enforceable by these signatures. |
| Corporate action values/source hash/terms edits | Signed terms/source hashes bind the current action record; identity lacks ISIN (F-07). |
| Key file permissions, path/reparse point, registry ACL, interruption recovery | Not fully verified; see F-01/F-08 and limitations below. |

## Regression testing

The Phase 4.1.3.3 tests passed with seven **expected failures** as listed above. Earlier Phase 4.1.2/4.1.3/4.1.3.1/4.1.3.2, strategy, backtest and walk-forward runs were not changed by this audit. The full repository run previously had two known unrelated failures: `test_root_matches_the_reel` (repository layout) and `test_no_em_dashes_and_no_personal_email` (an em dash in the existing `backtest_audit.md`). Those tests and report were not modified in this audit. Final regression runs are recorded in the completion response.

## Safety decision

- **Production trust provisioning:** No.
- **Official historical data imports:** No, because production keys/anchor/ACLs and independent rollback protection are not established.
- **Paper-trading eligibility:** No. No Phase 4.2 feature is authorized by this audit.
- **Phase 4.1.3.3 classification:** **FAIL** until F-01 through F-04 are remediated and independently retested; F-05 through F-09 and operational controls also require resolution or formally accepted mitigation.
