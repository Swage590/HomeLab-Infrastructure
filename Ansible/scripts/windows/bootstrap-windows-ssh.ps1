#Requires -RunAsAdministrator
<#
.SYNOPSIS
    One-time bootstrap for integrating a Windows workstation (witch-w / wizard-w)
    into Swage Homelab Ansible management over OpenSSH + HashiCorp Vault SSH CA.

.DESCRIPTION
    Idempotent elevated PowerShell script (compatible with Windows PowerShell 5.1
    and PowerShell 7). Performs the minimum host-side setup required so the Ansible
    control node (wizard / witch / hermes) can connect via `run-ansible.sh`:

      1. Imports Swage Root & Intermediate CAs from Vault into LocalMachine stores.
      2. Installs & starts Windows OpenSSH Server (sshd) with PowerShell default shell.
      3. Opens Windows Firewall TCP/22 scoped strictly to homelab LAN + WireGuard subnets.
      4. Configures Vault SSH Client CA (TrustedUserCAKeys + AuthorizedPrincipalsFile)
         with locked SYSTEM/Administrators ACLs, plus system-wide SSH Host CA trust.
      5. Validates sshd_config (`sshd -t`) and restarts sshd.

    After running this script once on the Windows host, sign the host SSH cert and
    run the `windows-client` Ansible role from a jumpbox:
      ansible-playbook playbooks/vault-host-certs-windows.yml -e target_hosts='["witch-w"]'
      ./run-ansible.sh -l witch-w --check --diff

.EXAMPLE
    .\bootstrap-windows-ssh.ps1
.EXAMPLE
    .\bootstrap-windows-ssh.ps1 -ExpectedHostname witch-w -RenameIfMismatch
#>

[CmdletBinding()]
param(
    [string]$VaultAddr = "https://vault.swage:8200",
    [string[]]$AllowedPrincipals = @("swage"),
    [string[]]$AllowedSubnets = @("10.59.20.0/24", "10.59.21.0/24"),
    [string]$ExpectedHostname = "",
    [switch]$RenameIfMismatch
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# Ensure TLS 1.2+ on Windows PowerShell 5.1
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]::Tls13
} catch {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
}

$Utf8NoBom = [System.Text.UTF8Encoding]::new($false)

function Write-Step([string]$Message) {
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Write-Ok([string]$Message) {
    Write-Host "    [OK] $Message" -ForegroundColor Green
}

function Write-Warn([string]$Message) {
    Write-Host "    [WARN] $Message" -ForegroundColor Yellow
}

function Invoke-VaultGet {
    param(
        [Parameter(Mandatory)][string]$Path,
        [switch]$InsecureBootstrap
    )
    $uri = "$($VaultAddr.TrimEnd('/'))/$($Path.TrimStart('/'))"
    if (-not $InsecureBootstrap) {
        return (Invoke-RestMethod -Uri $uri -Method Get -TimeoutSec 15)
    }

    if ($PSVersionTable.PSVersion.Major -ge 7) {
        return (Invoke-RestMethod -Uri $uri -Method Get -TimeoutSec 15 -SkipCertificateCheck)
    }

    # Windows PowerShell 5.1 temporary cert-validation bypass for initial Root CA fetch only
    $prevCallback = [System.Net.ServicePointManager]::ServerCertificateValidationCallback
    try {
        [System.Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
        return (Invoke-RestMethod -Uri $uri -Method Get -TimeoutSec 15)
    } finally {
        [System.Net.ServicePointManager]::ServerCertificateValidationCallback = $prevCallback
    }
}

function Import-PemCertificateToStore {
    param(
        [Parameter(Mandatory)][string]$PemContent,
        [Parameter(Mandatory)][ValidateSet("Root", "CA")][string]$StoreName
    )
    $tmpFile = Join-Path $env:TEMP ("swage-ca-" + [guid]::NewGuid().ToString("N") + ".crt")
    try {
        [System.IO.File]::WriteAllText($tmpFile, $PemContent.Trim() + "`n", $Utf8NoBom)
        $certObj = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($tmpFile)
        $storePath = "Cert:\LocalMachine\$StoreName"
        $existing = Get-ChildItem -Path $storePath | Where-Object { $_.Thumbprint -eq $certObj.Thumbprint }
        if ($existing) {
            Write-Ok "Certificate already trusted in $storePath ($($certObj.Subject), $($certObj.Thumbprint.Substring(0,12))...)"
        } else {
            Import-Certificate -FilePath $tmpFile -CertStoreLocation $storePath | Out-Null
            Write-Ok "Imported certificate into $storePath ($($certObj.Subject))"
        }
    } finally {
        if (Test-Path $tmpFile) { Remove-Item $tmpFile -Force }
    }
}

function Set-StrictSshAcl {
    param([Parameter(Mandatory)][string]$Path)
    # Use well-known SIDs so ACLs work regardless of Windows UI language:
    # *S-1-5-18 = NT AUTHORITY\SYSTEM, *S-1-5-32-544 = BUILTIN\Administrators
    $null = & icacls.exe $Path /inheritance:r /grant "*S-1-5-18:(F)" /grant "*S-1-5-32-544:(F)"
    if ($LASTEXITCODE -ne 0) {
        throw "icacls failed for $Path (exit $LASTEXITCODE)"
    }
}

# -----------------------------------------------------------------------------
# 0. Optional hostname check
# -----------------------------------------------------------------------------
Write-Step "Checking Windows hostname"
Write-Ok "Current hostname: $env:COMPUTERNAME (user: $env:USERNAME)"
$needsReboot = $false
if ($ExpectedHostname -and ($env:COMPUTERNAME -ne $ExpectedHostname)) {
    if ($RenameIfMismatch) {
        Rename-Computer -NewName $ExpectedHostname -Force
        $needsReboot = $true
        Write-Warn "Scheduled rename from '$env:COMPUTERNAME' to '$ExpectedHostname' (reboot required after bootstrap)."
    } else {
        Write-Warn "Hostname is '$env:COMPUTERNAME' (expected '$ExpectedHostname'). Pass -RenameIfMismatch or run: Rename-Computer -NewName '$ExpectedHostname' -Restart"
    }
}

# -----------------------------------------------------------------------------
# 1. Vault PKI Root & Intermediate CA trust
# -----------------------------------------------------------------------------
Write-Step "Fetching and trusting Swage Vault PKI CAs ($VaultAddr)"
try {
    $rootCaPem = Invoke-VaultGet -Path "v1/pki_root/ca/pem"
    $intCaPem  = Invoke-VaultGet -Path "v1/pki_int/ca/pem"
} catch {
    Write-Warn "Swage Root CA not yet trusted locally — using bootstrap TLS fetch for public CA certs."
    $rootCaPem = Invoke-VaultGet -Path "v1/pki_root/ca/pem" -InsecureBootstrap
    $intCaPem  = Invoke-VaultGet -Path "v1/pki_int/ca/pem"  -InsecureBootstrap
}

Import-PemCertificateToStore -PemContent $rootCaPem -StoreName Root
Import-PemCertificateToStore -PemContent $intCaPem  -StoreName CA

# Verify subsequent fetches succeed with full TLS validation
$sshClientCaPub = (Invoke-VaultGet -Path "v1/ssh-client-signer/public_key").Trim()
$sshHostCaPub   = (Invoke-VaultGet -Path "v1/ssh-host-signer/public_key").Trim()
if (-not $sshClientCaPub.StartsWith("ssh-") -or -not $sshHostCaPub.StartsWith("ssh-")) {
    throw "Unexpected Vault SSH CA public key format."
}
Write-Ok "Fetched Vault SSH Client CA and Host CA over verified TLS"

# -----------------------------------------------------------------------------
# 2. Install and enable Windows OpenSSH Server
# -----------------------------------------------------------------------------
Write-Step "Ensuring Windows OpenSSH Server is installed and running"
$sshdExe = Join-Path $env:WINDIR "System32\OpenSSH\sshd.exe"
if (-not (Test-Path $sshdExe)) {
    $cap = Get-WindowsCapability -Online | Where-Object { $_.Name -like "OpenSSH.Server*" } | Select-Object -First 1
    if (-not $cap) {
        throw "OpenSSH.Server Windows capability not found."
    }
    if ($cap.State -ne "Installed") {
        Write-Host "    Installing $($cap.Name)..."
        Add-WindowsCapability -Online -Name $cap.Name | Out-Null
    }
}
Write-Ok "OpenSSH Server binary present: $sshdExe"

Set-Service -Name sshd -StartupType Automatic
$svc = Get-Service -Name sshd
if ($svc.Status -ne "Running") {
    Start-Service -Name sshd
    Start-Sleep -Seconds 2
}
Write-Ok "sshd service is Running (StartupType: Automatic)"

# Configure default OpenSSH shell to Windows PowerShell (required for Ansible ansible_shell_type=powershell)
$sshRegPath = "HKLM:\SOFTWARE\OpenSSH"
if (-not (Test-Path $sshRegPath)) {
    New-Item -Path $sshRegPath -Force | Out-Null
}
$psShell = Join-Path $env:WINDIR "System32\WindowsPowerShell\v1.0\powershell.exe"
New-ItemProperty -Path $sshRegPath -Name DefaultShell -Value $psShell -PropertyType String -Force | Out-Null
Write-Ok "Set OpenSSH DefaultShell to $psShell"

# -----------------------------------------------------------------------------
# 3. Windows Firewall (LAN + WireGuard scoped TCP/22)
# -----------------------------------------------------------------------------
Write-Step "Configuring Windows Firewall for OpenSSH (TCP/22 scoped to $($AllowedSubnets -join ', '))"
$ruleName = "OpenSSH-Server-In-Homelab"
$existingRule = Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue
if ($existingRule) {
    Set-NetFirewallRule -Name $ruleName -Enabled True -Direction Inbound -Action Allow -Profile Any | Out-Null
    Set-NetFirewallAddressFilter -InputObject ($existingRule | Get-NetFirewallAddressFilter) -RemoteAddress $AllowedSubnets | Out-Null
    Write-Ok "Updated firewall rule '$ruleName'"
} else {
    New-NetFirewallRule `
        -Name $ruleName `
        -DisplayName "OpenSSH Server (Homelab LAN/WG)" `
        -Enabled True `
        -Direction Inbound `
        -Protocol TCP `
        -Action Allow `
        -LocalPort 22 `
        -RemoteAddress $AllowedSubnets `
        -Profile Any | Out-Null
    Write-Ok "Created firewall rule '$ruleName'"
}

# Disable Windows' default world-open OpenSSH rule if present (keeps laptops safe off-LAN)
$defaultRule = Get-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -ErrorAction SilentlyContinue
if ($defaultRule -and $defaultRule.Enabled -eq "True") {
    Disable-NetFirewallRule -Name "OpenSSH-Server-In-TCP" | Out-Null
    Write-Ok "Disabled default unrestricted rule 'OpenSSH-Server-In-TCP'"
}

# -----------------------------------------------------------------------------
# 4. Vault SSH Client CA + AuthorizedPrincipals + Host CA Trust
# -----------------------------------------------------------------------------
Write-Step "Configuring Vault SSH CA authentication in C:\ProgramData\ssh"
$sshDataDir = Join-Path $env:ProgramData "ssh"
if (-not (Test-Path $sshDataDir)) {
    New-Item -ItemType Directory -Path $sshDataDir -Force | Out-Null
}

$trustedCaPath  = Join-Path $sshDataDir "trusted_user_ca_keys"
$principalsPath = Join-Path $sshDataDir "authorized_principals"
$knownHostsPath = Join-Path $sshDataDir "ssh_known_hosts"
$sshdConfigPath = Join-Path $sshDataDir "sshd_config"

[System.IO.File]::WriteAllText($trustedCaPath, $sshClientCaPub + "`n", $Utf8NoBom)
Set-StrictSshAcl -Path $trustedCaPath
Write-Ok "Wrote $trustedCaPath (ACL locked to SYSTEM + Administrators)"

$principalsContent = (($AllowedPrincipals | ForEach-Object { $_.Trim() } | Where-Object { $_ }) -join "`n") + "`n"
[System.IO.File]::WriteAllText($principalsPath, $principalsContent, $Utf8NoBom)
Set-StrictSshAcl -Path $principalsPath
Write-Ok "Wrote $principalsPath (principals: $($AllowedPrincipals -join ', '))"

# System-wide SSH Host CA trust
$hostCaLine = "@cert-authority * $sshHostCaPub"
$existingKnown = if (Test-Path $knownHostsPath) { [System.IO.File]::ReadAllText($knownHostsPath) } else { "" }
$filteredKnown = ($existingKnown -split "`r?`n") | Where-Object { $_ -and ($_ -notmatch '^@cert-authority \* ssh-ed25519 ') }
$updatedKnown = (($filteredKnown + $hostCaLine) -join "`n") + "`n"
[System.IO.File]::WriteAllText($knownHostsPath, $updatedKnown, $Utf8NoBom)
Write-Ok "Updated $knownHostsPath with Vault SSH Host CA"

# Patch sshd_config idempotently BEFORE the first Match directive
if (-not (Test-Path $sshdConfigPath)) {
    throw "Expected sshd_config at $sshdConfigPath (did sshd fail initial start?)."
}

$sshDataDirPosix = $sshDataDir -replace '\\', '/'
$beginMarker = "# BEGIN SWAGE VAULT SSH MANAGED BLOCK"
$endMarker   = "# END SWAGE VAULT SSH MANAGED BLOCK"
$managedBlock = @(
    $beginMarker
    "PubkeyAuthentication yes"
    "TrustedUserCAKeys $sshDataDirPosix/trusted_user_ca_keys"
    "AuthorizedPrincipalsFile $sshDataDirPosix/authorized_principals"
    $endMarker
) -join "`r`n"

$rawConfig = [System.IO.File]::ReadAllText($sshdConfigPath)
# Remove any existing managed block first
$blockPattern = "(?ms)\r?\n?$([regex]::Escape($beginMarker)).*?$([regex]::Escape($endMarker))\r?\n?"
$cleanConfig = [regex]::Replace($rawConfig, $blockPattern, "`r`n").TrimEnd()

# Insert before the first `Match ` block so global directives stay outside Match scope
$matchRegex = [regex]::new("(?m)^\s*Match\s+", [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
$m = $matchRegex.Match($cleanConfig)
if ($m.Success) {
    $before = $cleanConfig.Substring(0, $m.Index).TrimEnd()
    $after  = $cleanConfig.Substring($m.Index)
    $newConfig = $before + "`r`n`r`n" + $managedBlock + "`r`n`r`n" + $after + "`r`n"
} else {
    $newConfig = $cleanConfig + "`r`n`r`n" + $managedBlock + "`r`n"
}

$backupPath = "$sshdConfigPath.bak"
if (-not (Test-Path $backupPath)) {
    Copy-Item -Path $sshdConfigPath -Destination $backupPath
}
[System.IO.File]::WriteAllText($sshdConfigPath, $newConfig, $Utf8NoBom)

# Validate sshd_config syntax before restarting
Write-Step "Validating sshd_config and restarting sshd"
& $sshdExe -t -f $sshdConfigPath
if ($LASTEXITCODE -ne 0) {
    throw "sshd -t validation failed! Review $sshdConfigPath (backup at $backupPath)."
}
Restart-Service -Name sshd
Write-Ok "sshd validated and restarted cleanly"

# -----------------------------------------------------------------------------
# Summary
# -----------------------------------------------------------------------------
$ecdsaPubPath = Join-Path $sshDataDir "ssh_host_ecdsa_key.pub"
Write-Host "`n============================================================" -ForegroundColor Green
Write-Host " Windows OpenSSH + Vault SSH CA bootstrap complete!" -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green
Write-Host " Hostname : $env:COMPUTERNAME"
Write-Host " User     : $env:USERNAME"
Write-Host " SSH Port : 22 (allowed subnets: $($AllowedSubnets -join ', '))"
if (Test-Path $ecdsaPubPath) {
    Write-Host " Host Key : $ecdsaPubPath"
}
if ($needsReboot) {
    Write-Warn "A reboot is pending to complete the hostname rename."
}
Write-Host "`nNext steps from a Linux jumpbox (wizard / witch / hermes):" -ForegroundColor Cyan
Write-Host "  1. Ensure DNS A record '$($env:COMPUTERNAME.ToLower()).swage' resolves to this host."
Write-Host "  2. Sign the Vault SSH host certificate:"
Write-Host "       cd ~/HomeLab-Infrastructure/Ansible"
Write-Host "       ./run-ansible.sh --skip-sync -p playbooks/vault-host-certs-windows.yml -l $($env:COMPUTERNAME.ToLower())"
Write-Host "  3. Dry-run Ansible:"
Write-Host "       ./run-ansible.sh -l $($env:COMPUTERNAME.ToLower()) --check --diff"
