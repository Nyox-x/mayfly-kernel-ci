<#
.SYNOPSIS
  Safe PC-side boot_b.img repacker & 4-assertion offline verifier for Xiaomi 12S (mayfly).

.DESCRIPTION
  1. Never runs `fastboot flash` — strictly repacks and runs 4 offline assertions:
     (a) unpacked kernel SHA256 == input Image SHA256
     (b) unpacked ramdisk.cpio SHA256 == original boot_b ramdisk SHA256 (byte-for-byte intact)
     (c) AVB0 descriptor image_size == original partition image_size (via scripts/fix_avb_hash.py)
     (d) AVB0 SHA256 digest verified clean (zero touch to vbmeta_b)
  2. Defaults to `local_backups\boot_b_alphacore_v3.1.1.img` (active slot _b ramdisk baseline).
  3. Note: Xiaomi 12S SM8450 ABL returns OKAY for `fastboot boot` on boot_v4 but falls back to
     flash within 0-3s; therefore RAM boot is NOT used as the primary workflow.

.EXAMPLE
  # Standard safe offline repack (default slot _b stock ramdisk, no fastboot executed)
  .\tools\repack-and-test.ps1 -ImagePath .\out\ci-latest\*\Image

.EXAMPLE
  # Repack with a custom base boot image
  .\tools\repack-and-test.ps1 -ImagePath .\out\ci-latest\*\Image -StockBoot .\local_backups\boot_b_alphacore_v3.1.1.img
#>

[CmdletBinding()]
param(
    [string]$ImagePath,
    [string]$StockBoot,
    [string]$MagiskBoot,
    [switch]$PullStockBoot,
    [string]$PhoneBackupPath = '/data/adb/backup_opt_20261202/boot_a_5.10.269_20261206.img',
    [string]$AdbSerial,
    [switch]$BootNow
)

$ErrorActionPreference = 'Stop'

function Resolve-Tool {
    param([string]$Name, [string[]]$Fallbacks)
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in $Fallbacks) {
        if ($p -and (Test-Path $p)) { return $p }
    }
    throw "Required tool not found: $Name"
}

function Get-Sha256 {
    param([string]$Path)
    return (Get-FileHash -Algorithm SHA256 -Path $Path).Hash.ToLowerInvariant()
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $StockBoot) {
    $slotBBackup = Join-Path $repoRoot 'local_backups\boot_b_alphacore_v3.1.1.img'
    $slotABackup = Join-Path $repoRoot 'local_backups\boot_a_orig.img'
    $StockBoot = if (Test-Path $slotBBackup) { $slotBBackup } else { $slotABackup }
}
$backupDir = Join-Path $repoRoot 'local_backups'
$outDir = Join-Path $repoRoot 'out'
New-Item -ItemType Directory -Path $backupDir, $outDir -Force | Out-Null

# Optional Mode 1: pull a boot backup from phone (read-only on phone)
if ($PullStockBoot) {
    $adb = Resolve-Tool -Name 'adb' -Fallbacks @('C:\platform-tools\adb.exe')
    $adbArgs = @()
    if ($AdbSerial) { $adbArgs += @('-s', $AdbSerial) }

    Write-Host "[*] Checking ADB connection..."
    & $adb @adbArgs get-state | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "No ADB device connected. Run 'adb connect <IP>:5555' or plug USB first."
    }

    $tmpPhone = '/data/local/tmp/mayfly_stock_boot_pull.img'
    Write-Host "[*] Copying stock backup ($PhoneBackupPath) on phone (read-only)..."
    & $adb @adbArgs shell "su -c 'test -f $PhoneBackupPath && cp $PhoneBackupPath $tmpPhone && chmod 644 $tmpPhone && sha256sum $tmpPhone'"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to read $PhoneBackupPath on phone."
    }

    $dest = [System.IO.Path]::GetFullPath($StockBoot)
    Write-Host "[*] Pulling to $dest ..."
    & $adb @adbArgs pull $tmpPhone $dest
    $pullExit = $LASTEXITCODE
    & $adb @adbArgs shell "rm -f $tmpPhone" | Out-Null
    if ($pullExit -ne 0) { throw "adb pull failed." }

    $sha = Get-Sha256 $dest
    $sz = (Get-Item $dest).Length
    Write-Host "[+] Stock boot backup saved: $dest ($sz bytes, sha256=$sha)" -ForegroundColor Green
    if (-not $ImagePath) { exit 0 }
}

if (-not $ImagePath) {
    throw "Provide -ImagePath <path-to-CI-Image> (or pass -PullStockBoot first)."
}

$ImageFull = (Resolve-Path $ImagePath).Path
$StockFull = (Resolve-Path $StockBoot).Path

if (-not $MagiskBoot) {
    $MagiskBoot = Resolve-Tool -Name 'magiskboot' -Fallbacks @(
        'Z:\A\100\uotan\UotanToolbox\Bin\magiskboot.exe',
        'Z:\A\玩机工具箱\bin\tools\magiskboot.exe'
    )
}

Write-Host "=== Xiaomi 12S Safe Boot Repack (slot _b workflow) ===" -ForegroundColor Cyan
Write-Host "  magiskboot : $MagiskBoot"
Write-Host "  base boot  : $StockFull"
Write-Host "  new Image  : $ImageFull"

# Quick sanity check: uncompressed ARM64 Image magic ("ARMd" at offset 0x38)
$hdr = [System.IO.File]::ReadAllBytes($ImageFull)[0..63]
$magic = [System.Text.Encoding]::ASCII.GetString($hdr, 56, 4)
if ($magic -ne 'ARMd') {
    throw "Invalid ARM64 kernel Image magic ('$magic', expected 'ARMd'). Refusing to repack."
}

$imgSha = Get-Sha256 $ImageFull
$stockSha = Get-Sha256 $StockFull
Write-Host "  Image SHA256 : $imgSha"
Write-Host "  Base SHA256  : $stockSha"

# Extract Linux version banner from Image
$rawBytes = [System.IO.File]::ReadAllBytes($ImageFull)
$ascii = [System.Text.Encoding]::ASCII.GetString($rawBytes)
$mBanner = [regex]::Match($ascii, 'Linux version 5\.10\.[^\x00\r\n]{1,140}')
$banner = if ($mBanner.Success) { $mBanner.Value } else { '<not found>' }
Write-Host "  Banner       : $banner"

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$workDir = Join-Path $repoRoot "work\repack_$stamp"
$verifyDir = Join-Path $workDir 'verify'
New-Item -ItemType Directory -Path $workDir, $verifyDir -Force | Out-Null

$outImg = Join-Path $outDir "boot_mayfly_test_$stamp.img"

try {
    Push-Location $workDir
    Write-Host "`n[1/4] Unpacking base boot image..."
    & $MagiskBoot unpack -h $StockFull
    if ($LASTEXITCODE -ne 0) { throw "magiskboot unpack failed." }

    $origRamdiskSha = if (Test-Path (Join-Path $workDir 'ramdisk.cpio')) {
        Get-Sha256 (Join-Path $workDir 'ramdisk.cpio')
    } else { '<none>' }

    Write-Host "[2/4] Swapping kernel Image and repacking..."
    Copy-Item -LiteralPath $ImageFull -Destination (Join-Path $workDir 'kernel') -Force
    & $MagiskBoot repack $StockFull $outImg
    if ($LASTEXITCODE -ne 0) { throw "magiskboot repack failed." }
    Pop-Location

    Write-Host "[3/4] Syncing and verifying AVB0 descriptor (img_sz & SHA256)..."
    $avbFix = Join-Path $repoRoot 'scripts\fix_avb_hash.py'
    if (-not (Test-Path $avbFix)) {
        throw "Required AVB fixer missing: $avbFix"
    }
    $py = Resolve-Tool -Name 'python' -Fallbacks @('python3')
    & $py $avbFix $outImg
    if ($LASTEXITCODE -ne 0) { throw "AVB0 hash sync/verify failed!" }

    Write-Host "[4/4] Independent round-trip verification..."
    Push-Location $verifyDir
    & $MagiskBoot unpack -h $outImg
    if ($LASTEXITCODE -ne 0) { throw "Verification unpack failed!" }

    $verKernelSha = Get-Sha256 (Join-Path $verifyDir 'kernel')
    $verRamdiskSha = if (Test-Path (Join-Path $verifyDir 'ramdisk.cpio')) {
        Get-Sha256 (Join-Path $verifyDir 'ramdisk.cpio')
    } else { '<none>' }
    Pop-Location

    if ($verKernelSha -ne $imgSha) {
        throw "KERNEL SHA256 MISMATCH after repack! expected=$imgSha got=$verKernelSha"
    }
    if ($verRamdiskSha -ne $origRamdiskSha) {
        throw "RAMDISK SHA256 MISMATCH after repack! expected=$origRamdiskSha got=$verRamdiskSha"
    }

    $outSha = Get-Sha256 $outImg
    $outSize = (Get-Item $outImg).Length
    Write-Host "`n[+] REPACK VERIFIED 4/4 ASSERTIONS OK" -ForegroundColor Green
    Write-Host "    Output   : $outImg ($outSize bytes)"
    Write-Host "    SHA256   : $outSha"
    Write-Host "    Kernel   : MATCH ($verKernelSha)"
    Write-Host "    Ramdisk  : MATCH ($verRamdiskSha)"
    Write-Host "    AVB0     : img_sz & SHA256 VERIFIED"
} finally {
    if ((Get-Location).Path -like "$workDir*") { Pop-Location }
    Remove-Item -LiteralPath $workDir -Recurse -Force -ErrorAction SilentlyContinue
}

if ($BootNow) {
    Write-Warning "SM8450 mayfly ABL returns OKAY for 'fastboot boot' on boot_v4 but falls back to flash within 0-3s. Prefer manual boot_b flash + rollback-boot-b.ps1."
    $fastboot = Resolve-Tool -Name 'fastboot' -Fallbacks @('C:\platform-tools\fastboot.exe')
    Write-Host "`n[*] Checking fastboot device..."
    $devs = (& $fastboot devices) | Where-Object { $_ -match '\S' }
    if (-not $devs) {
        throw "No fastboot device detected. Boot phone into Fastboot mode first (adb reboot bootloader)."
    }
    & $fastboot boot $outImg
    if ($LASTEXITCODE -ne 0) { throw "fastboot boot failed with exit code $LASTEXITCODE" }
} else {
    Write-Host "`nNext step (manual authorized flash to active slot boot_b ONLY):" -ForegroundColor Yellow
    Write-Host "  1. Confirm active slot is 'b':   fastboot getvar current-slot"
    Write-Host "  2. Flash single partition only:  fastboot flash boot_b `"$outImg`""
    Write-Host "  3. Keep slot b active & reboot:  fastboot --set-active=b && fastboot reboot"
    Write-Host "  4. Verify after Android boots:   .\tools\verify-boot.ps1"
    Write-Host "  5. Instant 5s rollback if needed: .\tools\rollback-boot-b.ps1"
}
