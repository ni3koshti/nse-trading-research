"""Fail-closed Windows DACL and reparse-point checks for production trust paths."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


class WindowsTrustStorageError(ValueError):
    pass


_ACL_QUERY = r'''
$p = $env:NSE_TRUST_ACL_TARGET
if (-not (Test-Path -LiteralPath $p)) { exit 11 }
$item = Get-Item -LiteralPath $p -Force -ErrorAction Stop
$reparse = (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)
$acl = Get-Acl -LiteralPath $p -ErrorAction Stop
$ownerSid = $acl.Owner.Translate([Security.Principal.SecurityIdentifier]).Value
$aces = @($acl.Access | ForEach-Object {
  $sid = $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
  $rights = if ($_.PSObject.Properties.Name -contains 'FileSystemRights') { [int]$_.FileSystemRights } else { [int]$_.RegistryRights }
  [ordered]@{ sid=$sid; rights=$rights; allow=($_.AccessControlType -eq 'Allow'); inherited=$_.IsInherited }
})
[ordered]@{ owner=$ownerSid; protected=$acl.AreAccessRulesProtected; reparse=$reparse; aces=$aces } | ConvertTo-Json -Compress -Depth 6
'''

_IDENTITY_QUERY = r'''
$sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
[ordered]@{ sid=$sid } | ConvertTo-Json -Compress
'''

# Write, delete and ACL-changing rights. Read-only service/user entries are allowed.
_WRITE_MASK = 2 | 4 | 16 | 64 | 256 | 65536 | 262144 | 524288
_REGISTRY_WRITE_MASK = 2 | 4 | 32 | 65536 | 262144 | 524288
_SYSTEM = "S-1-5-18"
_ADMINISTRATORS = "S-1-5-32-544"
_BROAD = {"S-1-5-32-545", "S-1-1-0", "S-1-5-11"}  # BUILTIN\Users, Everyone, Authenticated Users


def _query_acl(target: str) -> dict:
    if os.name != "nt":
        raise WindowsTrustStorageError("Production trust storage requires Windows ACL verification")
    env = os.environ.copy()
    env["NSE_TRUST_ACL_TARGET"] = target
    try:
        result = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
                                 "-Command", _ACL_QUERY], capture_output=True, text=True,
                                timeout=10, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise WindowsTrustStorageError(f"Cannot verify trust-storage ACL: {exc}") from None
    if result.returncode != 0:
        raise WindowsTrustStorageError(f"Trust-storage ACL query failed ({result.returncode})")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        raise WindowsTrustStorageError("Trust-storage ACL query returned malformed data") from None


def _check_path_reparse(path: Path) -> None:
    if not path.exists() or path.is_symlink():
        raise WindowsTrustStorageError(f"Trust path is missing or is a symlink: {path}")
    check_paths = [path]
    check_paths.extend(parent for parent in path.parents if parent.exists())
    for item in check_paths:
        if item.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(item)):
            raise WindowsTrustStorageError(f"Trust path contains a symlink or junction: {item}")
        record = _query_acl(str(item))
        if record.get("reparse"):
            raise WindowsTrustStorageError(f"Trust path contains a reparse point: {item}")


def verify_trust_directory(path: str | Path, *, service_sid: str) -> None:
    path = Path(path)
    _check_path_reparse(path)
    record = _query_acl(str(path))
    if not record.get("protected"):
        raise WindowsTrustStorageError("Trust directory DACL still inherits permissions")
    allowed_writers = {_SYSTEM, _ADMINISTRATORS, service_sid}
    for ace in record.get("aces", []):
        if ace.get("allow") and (int(ace.get("rights", 0)) & _WRITE_MASK):
            if ace.get("sid") not in allowed_writers:
                raise WindowsTrustStorageError(f"Unapproved write-capable trust-directory ACE: {ace.get('sid')}")
    if not allowed_writers.issubset({x.get("sid") for x in record.get("aces", []) if x.get("allow")}):
        raise WindowsTrustStorageError("Required SYSTEM, Administrators and service ACEs are missing")


def verify_trust_file(path: str | Path, *, service_sid: str) -> None:
    path = Path(path)
    _check_path_reparse(path)
    record = _query_acl(str(path))
    allowed_writers = {_SYSTEM, _ADMINISTRATORS, service_sid}
    for ace in record.get("aces", []):
        if ace.get("allow") and int(ace.get("rights", 0)) & _WRITE_MASK:
            if ace.get("sid") not in allowed_writers:
                raise WindowsTrustStorageError(f"Unapproved write-capable trust-file ACE: {ace.get('sid')}")


def verify_private_key_file(path: str | Path, *, owner_sid: str) -> None:
    path = Path(path)
    _check_path_reparse(path)
    record = _query_acl(str(path))
    try:
        owner_sid_actual = record["owner"]
    except KeyError:
        raise WindowsTrustStorageError("Private-key ACL owner is unavailable") from None
    if owner_sid_actual not in (owner_sid, _SYSTEM, _ADMINISTRATORS):
        raise WindowsTrustStorageError("Private-key file has an unapproved owner")
    allowed = {owner_sid, _SYSTEM, _ADMINISTRATORS}
    for ace in record.get("aces", []):
        if ace.get("allow") and int(ace.get("rights", 0)) & _WRITE_MASK:
            if ace.get("sid") not in allowed:
                raise WindowsTrustStorageError(f"Unapproved private-key write ACE: {ace.get('sid')}")


def verify_registry_key(path: str = r"HKLM:\SOFTWARE\NSEPaperTrust", *, service_sid: str | None = None) -> None:
    record = _query_acl(path)
    if not record.get("protected"):
        raise WindowsTrustStorageError("Trust registry DACL must disable inherited permissions")
    allowed_writers = {_SYSTEM, _ADMINISTRATORS}
    for ace in record.get("aces", []):
        if ace.get("allow") and int(ace.get("rights", 0)) & _REGISTRY_WRITE_MASK:
            if ace.get("sid") not in allowed_writers:
                raise WindowsTrustStorageError(f"Unapproved writable trust-registry ACE: {ace.get('sid')}")
    if record.get("reparse"):
        raise WindowsTrustStorageError("Trust registry path is not a normal registry key")
    if service_sid and service_sid not in {x.get("sid") for x in record.get("aces", []) if x.get("allow")}:
        raise WindowsTrustStorageError("Designated service identity lacks trust-registry read access")


def current_windows_sid() -> str:
    if os.name != "nt":
        raise WindowsTrustStorageError("Authenticated submitter identity requires Windows")
    try:
        result = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
                                 "-Command", _IDENTITY_QUERY], capture_output=True, text=True,
                                timeout=5, check=True)
        sid = json.loads(result.stdout).get("sid", "")
    except Exception as exc:
        raise WindowsTrustStorageError(f"Cannot authenticate current Windows principal: {exc}") from None
    if not isinstance(sid, str) or not sid.startswith("S-1-"):
        raise WindowsTrustStorageError("Current Windows principal SID is malformed")
    return sid
