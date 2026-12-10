<#
One-time elevated provisioning helper. REVIEW BEFORE USE.
This script is intentionally not executed by Phase 4.1.3.4.
It does not create or import private keys, market data, or approvals.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^S-1-5-80-(\d+-){4}\d+$')][string]$ServiceSid,
    [Parameter(Mandatory=$true)][string]$PaperDataRoot,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$RootFingerprint,
    [Parameter(Mandatory=$true)][ValidatePattern('^https://')][string]$WitnessUrl,
    [Parameter(Mandatory=$true)][string]$WitnessPublicKeyBase64,
    [Parameter(Mandatory=$true)][string]$WitnessClientCertificate,
    [Parameter(Mandatory=$true)][string]$WitnessClientPrivateKey
)

$ErrorActionPreference = 'Stop'
$TrustDirectory = 'C:\ProgramData\NSEPaperTrust'
$RegistryPath = 'SOFTWARE\NSEPaperTrust'
$SystemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$AdminsSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
$Service = [Security.Principal.SecurityIdentifier]::new($ServiceSid)
$UsersSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-32-545')
$EveryoneSid = [Security.Principal.SecurityIdentifier]::new('S-1-1-0')
$AuthUsersSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-11')

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $identity.Groups -or -not ($identity.Groups.Value -contains $AdminsSid.Value)) {
    throw 'Run this provisioning script from an elevated Administrators session.'
}
if (Test-Path -LiteralPath $TrustDirectory) {
    throw "Refusing to adopt or rewrite an existing trust directory: $TrustDirectory"
}
if (Test-Path -LiteralPath "HKLM:\$RegistryPath") {
    throw "Refusing to adopt or rewrite an existing trust registry key: HKLM:\$RegistryPath"
}
$keyBytes = [Convert]::FromBase64String($WitnessPublicKeyBase64)
if ($keyBytes.Length -ne 32) { throw 'Witness public key must decode to 32 bytes.' }
if (-not (Test-Path -LiteralPath $WitnessClientCertificate) -or
    -not (Test-Path -LiteralPath $WitnessClientPrivateKey)) {
    throw 'Witness mTLS certificate and private-key files must already exist and be separately protected.'
}
$clientKey = (Resolve-Path -LiteralPath $WitnessClientPrivateKey).Path
$clientCert = (Resolve-Path -LiteralPath $WitnessClientCertificate).Path
foreach ($file in @($clientKey, $clientCert)) {
    $fi = Get-Item -LiteralPath $file -Force
    if ($fi.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Refusing reparse-point key/certificate path: $file" }
}
$keyAcl = [Security.AccessControl.FileSecurity]::new()
$keyAcl.SetAccessRuleProtection($true, $false)
$keyAcl.SetOwner($AdminsSid)
$keyAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $SystemSid, [Security.AccessControl.FileSystemRights]::FullControl,
    [Security.AccessControl.AccessControlType]::Allow))
$keyAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $AdminsSid, [Security.AccessControl.FileSystemRights]::FullControl,
    [Security.AccessControl.AccessControlType]::Allow))
$keyAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $Service, [Security.AccessControl.FileSystemRights]::Read,
    [Security.AccessControl.AccessControlType]::Allow))
Set-Acl -LiteralPath $clientKey -AclObject $keyAcl
$certAcl = [Security.AccessControl.FileSecurity]::new()
$certAcl.SetAccessRuleProtection($true, $false)
$certAcl.SetOwner($AdminsSid)
$certAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $SystemSid, [Security.AccessControl.FileSystemRights]::FullControl,
    [Security.AccessControl.AccessControlType]::Allow))
$certAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $AdminsSid, [Security.AccessControl.FileSystemRights]::FullControl,
    [Security.AccessControl.AccessControlType]::Allow))
$certAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $Service, [Security.AccessControl.FileSystemRights]::Read,
    [Security.AccessControl.AccessControlType]::Allow))
Set-Acl -LiteralPath $clientCert -AclObject $certAcl

New-Item -ItemType Directory -Path $TrustDirectory | Out-Null
$dirAcl = [Security.AccessControl.DirectorySecurity]::new()
$dirAcl.SetAccessRuleProtection($true, $false)
$dirAcl.SetOwner($AdminsSid)
$inherit = [Security.AccessControl.InheritanceFlags]::ContainerInherit -bor
           [Security.AccessControl.InheritanceFlags]::ObjectInherit
$propagation = [Security.AccessControl.PropagationFlags]::None
$dirAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $SystemSid, [Security.AccessControl.FileSystemRights]::FullControl, $inherit, $propagation,
    [Security.AccessControl.AccessControlType]::Allow))
$dirAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $AdminsSid, [Security.AccessControl.FileSystemRights]::FullControl, $inherit, $propagation,
    [Security.AccessControl.AccessControlType]::Allow))
$dirAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
    $Service, [Security.AccessControl.FileSystemRights]::ReadAndExecute, $inherit, $propagation,
    [Security.AccessControl.AccessControlType]::Allow))
Set-Acl -LiteralPath $TrustDirectory -AclObject $dirAcl

$registry = [Microsoft.Win32.Registry]::LocalMachine.CreateSubKey(
    $RegistryPath, [Microsoft.Win32.RegistryKeyPermissionCheck]::ReadWriteSubTree,
    [Microsoft.Win32.RegistryOptions]::None)
try {
    $regAcl = $registry.GetAccessControl()
    $regAcl.SetAccessRuleProtection($true, $false)
    $regAcl.SetOwner($AdminsSid)
    $regAcl.ResetAccessRule([Security.AccessControl.RegistryAccessRule]::new(
        $SystemSid, [Security.AccessControl.RegistryRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow))
    $regAcl.AddAccessRule([Security.AccessControl.RegistryAccessRule]::new(
        $AdminsSid, [Security.AccessControl.RegistryRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow))
    $regAcl.AddAccessRule([Security.AccessControl.RegistryAccessRule]::new(
        $Service, [Security.AccessControl.RegistryRights]::ReadKey,
        [Security.AccessControl.AccessControlType]::Allow))
    $registry.SetAccessControl($regAcl)
    $registry.SetValue('RootFingerprint', $RootFingerprint.ToLowerInvariant(),
        [Microsoft.Win32.RegistryValueKind]::String)
    $registry.SetValue('WitnessUrl', $WitnessUrl.TrimEnd('/'),
        [Microsoft.Win32.RegistryValueKind]::String)
    $registry.SetValue('WitnessPublicKey', $WitnessPublicKeyBase64,
        [Microsoft.Win32.RegistryValueKind]::String)
    $registry.SetValue('ServiceSid', $ServiceSid,
        [Microsoft.Win32.RegistryValueKind]::String)
    $registry.SetValue('PaperDataRoot', (Resolve-Path -LiteralPath $PaperDataRoot).Path,
        [Microsoft.Win32.RegistryValueKind]::String)
    $registry.SetValue('WitnessClientCertificate', $clientCert,
        [Microsoft.Win32.RegistryValueKind]::String)
    $registry.SetValue('WitnessClientPrivateKey', $clientKey,
        [Microsoft.Win32.RegistryValueKind]::String)
} finally {
    $registry.Dispose()
}

# Verify the resulting target ACLs and reject broad writable grants.
$broad = @($UsersSid.Value, $EveryoneSid.Value, $AuthUsersSid.Value)
$writeMask = [int]([Security.AccessControl.FileSystemRights]::WriteData -bor
    [Security.AccessControl.FileSystemRights]::AppendData -bor
    [Security.AccessControl.FileSystemRights]::WriteExtendedAttributes -bor
    [Security.AccessControl.FileSystemRights]::DeleteSubdirectoriesAndFiles -bor
    [Security.AccessControl.FileSystemRights]::WriteAttributes -bor
    [Security.AccessControl.FileSystemRights]::Delete -bor
    [Security.AccessControl.FileSystemRights]::ChangePermissions -bor
    [Security.AccessControl.FileSystemRights]::TakeOwnership)
$acl = Get-Acl -LiteralPath $TrustDirectory
if (-not $acl.AreAccessRulesProtected) { throw 'Trust directory DACL inheritance remains enabled.' }
foreach ($ace in $acl.Access) {
    $sid = $ace.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
    if ($ace.AccessControlType -eq 'Allow' -and
        ($ace.FileSystemRights.value__ -band $writeMask) -and
        @($SystemSid.Value, $AdminsSid.Value, $Service.Value) -notcontains $sid) {
        throw "Unapproved write ACE remains on trust directory: $sid"
    }
}
$regAclCheck = (Get-Acl -LiteralPath "HKLM:\$RegistryPath")
if (-not $regAclCheck.AreAccessRulesProtected) { throw 'Trust registry DACL inheritance remains enabled.' }
foreach ($ace in $regAclCheck.Access) {
    $sid = $ace.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value
    $registryWriteMask = [int]([Security.AccessControl.RegistryRights]::WriteKey -bor
        [Security.AccessControl.RegistryRights]::ChangePermissions -bor
        [Security.AccessControl.RegistryRights]::TakeOwnership)
    if ($ace.AccessControlType -eq 'Allow' -and
        ([int]$ace.RegistryRights -band $registryWriteMask) -and
        @($SystemSid.Value, $AdminsSid.Value) -notcontains $sid) {
        throw "Unapproved write ACE remains on trust registry: $sid"
    }
}
Write-Output "Trust storage and registry ACLs provisioned and checked. Root fingerprint: $RootFingerprint"
