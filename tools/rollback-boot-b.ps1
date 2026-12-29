<#
.SYNOPSIS
  One-click 5-second rollback script for Xiaomi 12S (mayfly) slot _b.
  Verifies backup SHA256, flashes boot_b, resets active slot to 'b', confirms current-slot == b, then reboots.
#>

[CmdletBinding()]
param(
    [string]$BackupBoot,
    [string]$ExpectedSha256 = '85765d5ffe0abf80133030565177f33e4a9fa7fa778fccece03ce84e9b173804'
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $BackupBoot) {
    $BackupBoot = Join-Path $repoRoot 'local_backups\boot_b_alphacore_v3.1.1.img'
}

$backupFull = (Resolve-Path $BackupBoot).Path
$actualSha = (Get-FileHash -Algorithm SHA256 -Path $backupFull).Hash.ToLowerInvariant()
if ($ExpectedSha256 -and ($actualSha -ne $ExpectedSha256.ToLowerInvariant())) {
    throw "Backup SHA256 mismatch! expected=$ExpectedSha256 got=$actualSha"
}
Write-Host "[+] Rollback backup verified: $backupFull (sha256=$actualSha)" -ForegroundColor Green

$fastboot = (Get-Command fastboot -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
if (-not $fastboot) { $fastboot = 'C:\platform-tools\fastboot.exe' }

$devs = (& $fastboot devices) | Where-Object { $_ -match '\S' }
if (-not $devs) {
    throw "No Fastboot device detected. Hold Power + Vol Down to enter Fastboot first."
}

Write-Host "[1/3] Flashing verified backup to boot_b..." -ForegroundColor Cyan
& $fastboot flash boot_b $backupFull
if ($LASTEXITCODE -ne 0) { throw "fastboot flash boot_b failed" }

Write-Host "[2/3] Resetting active slot to 'b' (prevents A/B auto-fallback to slot a)..." -ForegroundColor Cyan
& $fastboot --set-active=b
if ($LASTEXITCODE -ne 0) { throw "fastboot --set-active=b failed" }

$slotOut = (& $fastboot getvar current-slot 2>&1) | Out-String
if ($slotOut -notmatch 'current-slot:\s*b') {
    throw "Active slot verification failed! Output: $slotOut"
}
Write-Host "[+] Confirmed current-slot: b" -ForegroundColor Green

Write-Host "[3/3] Rebooting back to active AlphaCore kernel..." -ForegroundColor Cyan
& $fastboot reboot
if ($LASTEXITCODE -ne 0) { throw "fastboot reboot failed" }
Write-Host "[+] Rollback complete." -ForegroundColor Green
