<#
.SYNOPSIS
  Safe PC-side boot.img repacker and zero-write `fastboot boot` helper for Xiaomi 12S (mayfly).

.DESCRIPTION
  1. Never runs `fastboot flash` — strictly repacks and (optionally) runs `fastboot boot` in RAM.
  2. Verifies repacked boot.img by re-unpacking and checking exact SHA256 of both kernel Image
     and original ramdisk.cpio before allowing boot.
  3. Can optionally pull your phone's existing read-only stock boot backup from
     `/data/adb/backup_opt_20261202/boot_a_5.10.269_20261206.img` once.

.EXAMPLE
  # Step A (one-time): pull stock boot_a backup from phone into local_backups\
  .\tools\repack-and-test.ps1 -PullStockBoot

.EXAMPLE
  # Step B: repack downloaded CI Image with stock boot_a (DryRun - no fastboot command executed)
  .\tools\repack-and-test.ps1 -ImagePath .\dist\Image

.EXAMPLE
  # Step C: repack AND boot in RAM via fastboot boot (requires phone in Fastboot mode)
  .\tools\repack-and-test.ps1 -ImagePath .\dist\Image -BootNow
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
    $StockBoot = Join-Path $repoRoot 'local_backups\boot_a_orig.img'
}
$backupDir = Join-Path $repoRoot 'local_backups'
$outDir = Join-Path $repoRoot 'out'
New-Item -ItemType Directory -Path $backupDir, $outDir -Force | Out-Null

# Optional Mode 1: pull stock boot_a backup from phone (read-only on phone)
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

Write-Host "=== Xiaomi 12S Safe Boot Repack ===" -ForegroundColor Cyan
Write-Host "  magiskboot : $MagiskBoot"
Write-Host "  stock boot : $StockFull"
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
Write-Host "  Stock SHA256 : $stockSha"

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
    Write-Host "`n[1/3] Unpacking stock boot.img..."
    & $MagiskBoot unpack -h $StockFull
    if ($LASTEXITCODE -ne 0) { throw "magiskboot unpack failed." }

    $origRamdiskSha = if (Test-Path (Join-Path $workDir 'ramdisk.cpio')) {
        Get-Sha256 (Join-Path $workDir 'ramdisk.cpio')
    } else { '<none>' }

    Write-Host "[2/3] Swapping kernel Image and repacking..."
    Copy-Item -LiteralPath $ImageFull -Destination (Join-Path $workDir 'kernel') -Force
    & $MagiskBoot repack $StockFull $outImg
    if ($LASTEXITCODE -ne 0) { throw "magiskboot repack failed." }
    Pop-Location

    $avbFix = Join-Path $repoRoot 'scripts\fix_avb_hash.py'
    if (Test-Path $avbFix) {
        $py = Resolve-Tool -Name 'python' -Fallbacks @('python3')
        & $py $avbFix $outImg
        if ($LASTEXITCODE -ne 0) { throw "AVB0 hash sync/verify failed!" }
    }

    Write-Host "[3/3] Independent round-trip verification..."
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
    Write-Host "`n[+] REPACK VERIFIED 100% OK" -ForegroundColor Green
    Write-Host "    Output   : $outImg ($outSize bytes)"
    Write-Host "    SHA256   : $outSha"
    Write-Host "    Kernel   : MATCH ($verKernelSha)"
    Write-Host "    Ramdisk  : MATCH ($verRamdiskSha)"
} finally {
    if ((Get-Location).Path -like "$workDir*") { Pop-Location }
    Remove-Item -LiteralPath $workDir -Recurse -Force -ErrorAction SilentlyContinue
}

if ($BootNow) {
    $fastboot = Resolve-Tool -Name 'fastboot' -Fallbacks @('C:\platform-tools\fastboot.exe')
    Write-Host "`n[*] Checking fastboot device..."
    $devs = (& $fastboot devices) | Where-Object { $_ -match '\S' }
    if (-not $devs) {
        throw "No fastboot device detected. Boot phone into Fastboot mode first (adb reboot bootloader)."
    }
    Write-Host "[*] Executing ZERO-WRITE RAM boot: fastboot boot $outImg" -ForegroundColor Yellow
    Write-Host "    (If anything goes wrong, hold Power button to reboot -> phone returns to previous kernel untouched!)"
    & $fastboot boot $outImg
    if ($LASTEXITCODE -ne 0) { throw "fastboot boot failed with exit code $LASTEXITCODE" }
    Write-Host "[+] RAM boot triggered! Wait ~30s and run .\tools\verify-boot.ps1" -ForegroundColor Green
} else {
    Write-Host "`nNext step (verify active slot first; note SM8450 ABL may ignore fastboot boot for boot_v4):" -ForegroundColor Yellow
    Write-Host "  1. Always back up active slot boot_<a|b> first and note active slot (fastboot getvar current-slot)."
    Write-Host "  2. If rollback is ever needed after flashing boot_b, ALWAYS restore BOTH partition and active slot:"
    Write-Host "       fastboot flash boot_b `"<backup-boot_b.img>`" && fastboot --set-active=b && fastboot reboot"
    Write-Host "  3. After Android boots, run: .\tools\verify-boot.ps1"
}
