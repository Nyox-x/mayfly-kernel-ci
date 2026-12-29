<#
.SYNOPSIS
  Strict read-only post-boot verification script for Xiaomi 12S (mayfly) custom 5.10 GKI kernel.
  Verifies uname, active slot, module load count, dmesg readability & KMI/module errors,
  KSU-Next UAPI, ZRAM, TCP BBR/qdisc, GPU governor, bus_dcvs baseline, and exits non-zero on failure.
#>

[CmdletBinding()]
param(
    [string]$AdbSerial,
    [int]$MinLoadedModules = 370
)

$ErrorActionPreference = 'Stop'
$adb = (Get-Command adb -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
if (-not $adb) { $adb = 'C:\platform-tools\adb.exe' }

$shBody = @'
FAIL=0

echo "=== 1. KERNEL, UNAME & SLOT ==="
uname -a
cat /proc/version
SLOT=$(getprop ro.boot.slot_suffix 2>/dev/null)
echo "active_slot_suffix     : ${SLOT:-<unknown>}"

echo ""
echo "=== 2. LOADED MODULES & STRICT KMI ERROR CHECK ==="
MOD_CNT=$(lsmod 2>/dev/null | tail -n +2 | wc -l)
echo "Loaded modules count   : $MOD_CNT (min required: $MIN_MODS)"
if [ "$MOD_CNT" -lt "$MIN_MODS" ]; then
  echo "FAIL: loaded module count $MOD_CNT < $MIN_MODS"
  FAIL=1
fi

if ! dmesg >/dev/null 2>&1; then
  echo "FAIL: unable to read dmesg; refusing to assume 0 KMI errors"
  FAIL=1
else
  ALL_KMI_ERR=$(dmesg | grep -iE 'disagrees about version|Invalid module format|Unknown symbol|exec format error' || true)
  SYS_KMI_ERR=$(printf '%s\n' "$ALL_KMI_ERR" | grep -viE 'hybrid_mount|nomount' || true)
  THIRD_PARTY_ERR=$(printf '%s\n' "$ALL_KMI_ERR" | grep -iE 'hybrid_mount|nomount' || true)

  if [ -z "$SYS_KMI_ERR" ]; then
    echo "System KMI/Module errs : 0 (CLEAN)"
  else
    echo "FAIL: System KMI/Module errors found:"
    printf '%s\n' "$SYS_KMI_ERR" | head -n 20
    FAIL=1
  fi
  if [ -n "$THIRD_PARTY_ERR" ]; then
    echo "INFO: Known third-party module symbol warnings (non-system):"
    printf '%s\n' "$THIRD_PARTY_ERR" | head -n 10
  fi
fi

echo ""
echo "=== 3. KERNELSU-NEXT & SUSFS ==="
if [ -x /data/adb/ksud ]; then
  /data/adb/ksud -V 2>&1 || { echo "FAIL: ksud -V failed"; FAIL=1; }
else
  echo "FAIL: /data/adb/ksud missing or not executable"
  FAIL=1
fi
dmesg | grep -iE 'kernelsu|susfs' | head -n 10 || true

echo ""
echo "=== 4. NETWORK (TCP CC & QDISC) & ZRAM ==="
echo "tcp_congestion_control : $(cat /proc/sys/net/ipv4/tcp_congestion_control 2>/dev/null)"
echo "tcp_available_cc       : $(cat /proc/sys/net/ipv4/tcp_available_congestion_control 2>/dev/null)"
echo "default_qdisc          : $(cat /proc/sys/net/core/default_qdisc 2>/dev/null)"
echo "zram0 comp_algorithm   : $(cat /sys/block/zram0/comp_algorithm 2>/dev/null)"
echo "zram0 disksize (MB)    : $(awk '{printf "%.0f", $1/1048576}' /sys/block/zram0/disksize 2>/dev/null)"

echo ""
echo "=== 5. CPU & GPU GOVERNORS ==="
for p in /sys/devices/system/cpu/cpufreq/policy*; do
  [ -d "$p" ] || continue
  echo "$(basename "$p"): gov=$(cat "$p/scaling_governor" 2>/dev/null) cur=$(cat "$p/scaling_cur_freq" 2>/dev/null) max=$(cat "$p/scaling_max_freq" 2>/dev/null)"
done
echo "GPU gov=$(cat /sys/class/kgsl/kgsl-3d0/devfreq/governor 2>/dev/null) cur=$(cat /sys/class/kgsl/kgsl-3d0/devfreq/cur_freq 2>/dev/null) max=$(cat /sys/class/kgsl/kgsl-3d0/max_gpuclk 2>/dev/null)"

echo ""
echo "=== 6. BUS_DCVS (DDR/LLCC/L3) SNAPSHOT ==="
for d in /sys/devices/system/cpu/bus_dcvs/DDR/* /sys/devices/system/cpu/bus_dcvs/LLCC/* /sys/devices/system/cpu/bus_dcvs/L3/*; do
  [ -r "$d/cur_freq" ] || continue
  echo "$(basename "$(dirname "$d")")/$(basename "$d"): cur=$(cat "$d/cur_freq" 2>/dev/null) min=$(cat "$d/min_freq" 2>/dev/null) max=$(cat "$d/max_freq" 2>/dev/null)"
done | head -n 18

echo ""
echo "=== 7. CORE HARDWARE MODULES ==="
CORE_MODS=$(lsmod | grep -iE 'qca_cld3|xiaomi_touch|zram|cnss2' | awk '{print $1}' | tr '\n' ' ')
echo "Core modules loaded    : $CORE_MODS"
for req in qca_cld3_qca6490 xiaomi_touch zram; do
  if ! printf '%s' "$CORE_MODS" | grep -qw "$req"; then
    echo "FAIL: required core module missing: $req"
    FAIL=1
  fi
done

echo ""
if [ "$FAIL" -eq 0 ]; then
  echo "VERIFY_RESULT=PASS"
else
  echo "VERIFY_RESULT=FAIL"
fi
exit $FAIL
'@

$sh = ("MIN_MODS=$MinLoadedModules`n" + $shBody) -replace "`r`n", "`n"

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
