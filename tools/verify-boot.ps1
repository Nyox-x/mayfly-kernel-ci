<#
.SYNOPSIS
  Read-only post-boot verification script for Xiaomi 12S (mayfly) custom 5.10 GKI kernel.
  Checks uname, module load count, KMI/vermagic errors, KSU-Next UAPI, ZRAM, TCP BBR, GPU governor,
  and bus_dcvs (ddr/llcc/l3) frequency baseline.
#>

[CmdletBinding()]
param(
    [string]$AdbSerial
)

$ErrorActionPreference = 'Stop'
$adb = (Get-Command adb -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
if (-not $adb) { $adb = 'C:\platform-tools\adb.exe' }

$adbArgs = @()
if ($AdbSerial) { $adbArgs += @('-s', $AdbSerial) }

$sh = @'
echo "=== 1. KERNEL & UNAME ==="
uname -a
cat /proc/version

echo ""
echo "=== 2. LOADED MODULES & KMI ERROR CHECK ==="
MOD_CNT=$(lsmod | tail -n +2 | wc -l)
echo "Loaded modules count: $MOD_CNT (expected ~385)"
KMI_ERR=$(dmesg | grep -iE 'disagrees about version|Invalid module format|Unknown symbol|exec format error' | head -n 20)
if [ -z "$KMI_ERR" ]; then
  echo "KMI/Module errors in dmesg: 0 (CLEAN)"
else
  echo "WARNING - KMI/Module errors found:"
  echo "$KMI_ERR"
fi

echo ""
echo "=== 3. KERNELSU-NEXT & SUSFS ==="
if [ -x /data/adb/ksud ]; then
  /data/adb/ksud -V 2>&1 || true
fi
dmesg | grep -iE 'kernelsu|susfs' | head -n 10 || true

echo ""
echo "=== 4. NETWORK (TCP CC) & ZRAM ==="
echo "tcp_congestion_control : $(cat /proc/sys/net/ipv4/tcp_congestion_control 2>/dev/null)"
echo "tcp_available_cc       : $(cat /proc/sys/net/ipv4/tcp_available_congestion_control 2>/dev/null)"
echo "zram0 comp_algorithm   : $(cat /sys/block/zram0/comp_algorithm 2>/dev/null)"
echo "zram0 disksize (MB)    : $(( $(cat /sys/block/zram0/disksize 2>/dev/null || echo 0) / 1048576 ))"

echo ""
echo "=== 5. CPU & GPU GOVERNORS ==="
for p in /sys/devices/system/cpu/cpufreq/policy*; do
  [ -d "$p" ] || continue
  echo "$(basename "$p"): gov=$(cat "$p/scaling_governor" 2>/dev/null) cur=$(cat "$p/scaling_cur_freq" 2>/dev/null) max=$(cat "$p/scaling_max_freq" 2>/dev/null)"
done
echo "GPU gov=$(cat /sys/class/kgsl/kgsl-3d0/devfreq/governor 2>/dev/null) cur=$(cat /sys/class/kgsl/kgsl-3d0/devfreq/cur_freq 2>/dev/null) max=$(cat /sys/class/kgsl/kgsl-3d0/max_gpuclk 2>/dev/null)"

echo ""
echo "=== 6. BUS_DCVS (DDR/LLCC/L3) BASELINE ==="
for d in /sys/devices/system/cpu/bus_dcvs/DDR/* /sys/devices/system/cpu/bus_dcvs/LLCC/* /sys/devices/system/cpu/bus_dcvs/L3/*; do
  [ -r "$d/cur_freq" ] || continue
  echo "$(basename "$(dirname "$d")")/$(basename "$d"): cur=$(cat "$d/cur_freq" 2>/dev/null) min=$(cat "$d/min_freq" 2>/dev/null) max=$(cat "$d/max_freq" 2>/dev/null)"
done | head -n 18

echo ""
echo "=== 7. WIFI / BT / TOUCH QUICK CHECK ==="
lsmod | grep -iE 'qca_cld3|xiaomi_touch|zram|cnss2' | awk '{print $1}' | tr '\n' ' '; echo ""
'@ -replace "`r`n", "`n"

$psi = New-Object System.Diagnostics.ProcessStartInfo
$psi.FileName = $adb
$argPrefix = if ($AdbSerial) { "-s $AdbSerial " } else { "" }
$psi.Arguments = "${argPrefix}shell `"su -c sh`""
$psi.UseShellExecute = $false
$psi.RedirectStandardInput = $true
$psi.RedirectStandardOutput = $true
$psi.RedirectStandardError = $true
$psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
$psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8

$p = [System.Diagnostics.Process]::Start($psi)
$p.StandardInput.Write($sh)
$p.StandardInput.Write("`nexit`n")
$p.StandardInput.Close()
$out = $p.StandardOutput.ReadToEnd()
$err = $p.StandardError.ReadToEnd()
$p.WaitForExit(30000) | Out-Null

Write-Output $out
if ($err) { Write-Warning $err }
if ($p.ExitCode -ne 0) { exit $p.ExitCode }
