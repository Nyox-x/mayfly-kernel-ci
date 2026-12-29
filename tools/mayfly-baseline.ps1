<#
.SYNOPSIS
  Zero-write, read-only 8-dimension baseline telemetry collector for Xiaomi 12S (mayfly).
  Never modifies any sysfs/proc/data state on the phone and never exports real app package names.

.DESCRIPTION
  Collects static snapshot + short delta (default 15s) across:
    1. Identity, active slot, loaded modules & exact KMI/third-party errors
    2. Latency, display refresh, CPU policy & governor residency
    3. Suspend stats, wakeup sources & idle residency
    4. Memory: PSI, vmstat (allocstall/refault), ZRAM & DAMON parameters
    5. Bus DCVS (DDR/LLCC/L3), GPU & power_supply real driver ownership / charging state
    6. Storage: F2FS mount/GC stats, blk-mq queue & UFS 3.1 (hibern8 / write_booster)
    7. Network: TCP CC, default_qdisc, live interface `tc qdisc`, TCP retransmit delta
    8. Recovery & Observability: sanitized cmdline, pstore/ramoops, tracefs events, BPF/BTF

.EXAMPLE
  .\tools\mayfly-baseline.ps1
  .\tools\mayfly-baseline.ps1 -DeltaSeconds 20 -AdbSerial 192.168.x.x:5555
#>

[CmdletBinding()]
param(
    [string]$AdbSerial,
    [int]$DeltaSeconds = 15,
    [string]$OutFile
)

$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$outDir = Join-Path $repoRoot 'out'
New-Item -ItemType Directory -Path $outDir -Force | Out-Null

if (-not $OutFile) {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $OutFile = Join-Path $outDir "baseline-$stamp.txt"
}

$adb = (Get-Command adb -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
if (-not $adb) { $adb = 'C:\platform-tools\adb.exe' }

$shBody = @'
set +e

echo "================================================================"
echo "Xiaomi 12S (mayfly) Read-Only 8-Dimension Baseline Report"
echo "Collected (device UTC): $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
echo "Delta window (sec)    : $DELTA"
echo "================================================================"

echo ""
echo "=== [1] IDENTITY, SLOT, MODULES & KMI/THIRD-PARTY ERRORS ==="
echo "uname -a               : $(uname -a)"
echo "proc_version           : $(cat /proc/version 2>/dev/null)"
echo "active_slot_suffix     : $(getprop ro.boot.slot_suffix 2>/dev/null)"
echo "uptime                 : $(cat /proc/uptime 2>/dev/null)"
MOD_LIST=$(lsmod 2>/dev/null | tail -n +2 | awk '{print $1}' | sort)
MOD_CNT=$(printf '%s\n' "$MOD_LIST" | grep -c .)
MOD_HASH=$(printf '%s\n' "$MOD_LIST" | sha256sum | awk '{print $1}')
echo "loaded_modules_count   : $MOD_CNT"
echo "loaded_modules_sha256  : $MOD_HASH"
if [ -x /data/adb/ksud ]; then
  echo "ksud_version           : $(/data/adb/ksud -V 2>&1)"
fi
echo "--- KMI/Symbol errors in dmesg ---"
dmesg 2>/dev/null | grep -iE 'disagrees about version|Invalid module format|Unknown symbol|exec format error' | head -n 30 || true
echo "--- KernelSU / SUSFS dmesg highlights ---"
dmesg 2>/dev/null | grep -iE 'kernelsu|susfs' | head -n 15 || true
echo "--- Mount summary (counts only, no private paths) ---"
echo "overlay_mounts         : $(mount | grep -c ' type overlay ')"
echo "ksu_related_mounts     : $(mount | grep -icE 'ksu|magisk|apatch')"

echo ""
echo "=== [2] LATENCY, DISPLAY REFRESH & CPU SCHEDULING ==="
echo "loadavg                : $(cat /proc/loadavg 2>/dev/null)"
echo "uclamp_min/max         : $(cat /proc/sys/kernel/sched_util_clamp_min 2>/dev/null) / $(cat /proc/sys/kernel/sched_util_clamp_max 2>/dev/null)"
echo "display_active_refresh : $(dumpsys display 2>/dev/null | grep -iE 'mActiveSfDisplayMode|renderFrameRate|mRefreshRate' | head -n 6 | tr '\n' '; ')"
for p in /sys/devices/system/cpu/cpufreq/policy*; do
  [ -d "$p" ] || continue
  pn=$(basename "$p")
  echo "$pn: gov=$(cat "$p/scaling_governor" 2>/dev/null) cur=$(cat "$p/scaling_cur_freq" 2>/dev/null) min=$(cat "$p/scaling_min_freq" 2>/dev/null) max=$(cat "$p/scaling_max_freq" 2>/dev/null)"
  if [ -r "$p/stats/time_in_state" ]; then
    echo "  top_time_in_state    : $(sort -k2 -nr "$p/stats/time_in_state" 2>/dev/null | head -n 5 | tr '\n' '; ')"
  fi
done

echo ""
echo "=== [3] SUSPEND, WAKEUP SOURCES & IDLE RESIDENCY (T0) ==="
if [ -d /sys/power/suspend_stats ]; then
  for f in /sys/power/suspend_stats/*; do
    [ -r "$f" ] && echo "suspend_stats.$(basename "$f")=$(cat "$f" 2>/dev/null)"
  done
elif [ -r /sys/kernel/debug/suspend_stats ]; then
  cat /sys/kernel/debug/suspend_stats 2>/dev/null
else
  echo "suspend_stats: not exposed"
fi
echo "--- Top wakeup sources (sysfs /sys/class/wakeup) ---"
if [ -d /sys/class/wakeup ]; then
  for w in /sys/class/wakeup/wakeup*; do
    [ -r "$w/name" ] || continue
    nm=$(cat "$w/name" 2>/dev/null)
    tot=$(cat "$w/total_time_ms" 2>/dev/null)
    act=$(cat "$w/active_count" 2>/dev/null)
    pre=$(cat "$w/prevent_suspend_time_ms" 2>/dev/null)
    [ "${tot:-0}" -gt 0 ] && printf '%s\t%s\t%s\t%s\n' "$tot" "${pre:-0}" "${act:-0}" "$nm"
  done | sort -k1 -nr | head -n 15 | awk -F'\t' '{printf "  total_ms=%-10s prevent_ms=%-8s count=%-8s name=%s\n", $1, $2, $3, $4}'
else
  echo "  /sys/class/wakeup not available"
fi
echo "--- CPU0, CPU4 & CPU7 cpuidle residency (usec) ---"
for c in cpu0 cpu4 cpu7; do
  line=""
  for st in /sys/devices/system/cpu/$c/cpuidle/state*; do
    [ -r "$st/name" ] || continue
    line="$line $(cat "$st/name" 2>/dev/null)=$(cat "$st/time" 2>/dev/null)"
  done
  echo "  $c:$line"
done

# Capture T0 counters for delta
VM_T0=$(grep -E '^(allocstall|pgscan_|pgsteal_|workingset_refault|pswpin|pswpout|compact_stall)' /proc/vmstat 2>/dev/null)
TCP_T0=$(awk '/^Tcp:/{if(NR>1) print}' /proc/net/snmp 2>/dev/null | tail -n 1)

echo ""
echo "=== [4] MEMORY, PSI, ZRAM & DAMON ==="
for p in cpu memory io; do
  [ -r "/proc/pressure/$p" ] && echo "psi.$p: $(tr '\n' '; ' < "/proc/pressure/$p")"
done
grep -E '^(MemTotal|MemFree|MemAvailable|Buffers|Cached|SwapCached|Active|Inactive|SwapTotal|SwapFree|Dirty|Writeback|AnonPages|Shmem|Slab|SReclaimable|SUnreclaim|KReclaimable):' /proc/meminfo 2>/dev/null
echo "--- Key vmstat counters (T0) ---"
printf '%s\n' "$VM_T0"
echo "--- ZRAM ---"
cat /proc/swaps 2>/dev/null
echo "zram0.comp_algorithm   : $(cat /sys/block/zram0/comp_algorithm 2>/dev/null)"
echo "zram0.disksize_mb      : $(awk '{printf "%.0f", $1/1048576}' /sys/block/zram0/disksize 2>/dev/null)"
echo "zram0.mm_stat          : $(cat /sys/block/zram0/mm_stat 2>/dev/null)"
echo "zram0.io_stat          : $(cat /sys/block/zram0/io_stat 2>/dev/null)"
echo "vm.swappiness/vfs/wm   : $(cat /proc/sys/vm/swappiness 2>/dev/null) / $(cat /proc/sys/vm/vfs_cache_pressure 2>/dev/null) / $(cat /proc/sys/vm/watermark_scale_factor 2>/dev/null)"
echo "--- DAMON Reclaim parameters (/sys/module/damon_reclaim/parameters) ---"
if [ -d /sys/module/damon_reclaim/parameters ]; then
  for f in /sys/module/damon_reclaim/parameters/*; do
    [ -r "$f" ] && echo "  $(basename "$f")=$(cat "$f" 2>/dev/null)"
  done
else
  echo "  /sys/module/damon_reclaim/parameters not exposed"
fi

echo ""
echo "=== [5] BUS_DCVS, GPU & POWER_SUPPLY DRIVER OWNERSHIP ==="
for d in /sys/devices/system/cpu/bus_dcvs/DDR/* /sys/devices/system/cpu/bus_dcvs/LLCC/* /sys/devices/system/cpu/bus_dcvs/L3/*; do
  [ -r "$d/cur_freq" ] || continue
  tag="$(basename "$(dirname "$d")")/$(basename "$d")"
  echo "$tag: cur=$(cat "$d/cur_freq" 2>/dev/null) min=$(cat "$d/min_freq" 2>/dev/null) max=$(cat "$d/max_freq" 2>/dev/null)"
  if [ -r "$d/stats/time_in_state" ]; then
    echo "  top_time_in_state    : $(sort -k2 -nr "$d/stats/time_in_state" 2>/dev/null | head -n 4 | tr '\n' '; ')"
  fi
done | head -n 30
echo "GPU: gov=$(cat /sys/class/kgsl/kgsl-3d0/devfreq/governor 2>/dev/null) cur=$(cat /sys/class/kgsl/kgsl-3d0/devfreq/cur_freq 2>/dev/null) min=$(cat /sys/class/kgsl/kgsl-3d0/devfreq/min_freq 2>/dev/null) max=$(cat /sys/class/kgsl/kgsl-3d0/max_gpuclk 2>/dev/null) busy=$(cat /sys/class/kgsl/kgsl-3d0/gpubusy 2>/dev/null)"
echo "--- power_supply ownership & read-only charging capabilities ---"
for ps in /sys/class/power_supply/*; do
  [ -d "$ps" ] || continue
  name=$(basename "$ps")
  drv=$(basename "$(readlink -f "$ps/device/driver" 2>/dev/null)" 2>/dev/null)
  type=$(cat "$ps/type" 2>/dev/null)
  status=$(cat "$ps/status" 2>/dev/null)
  cap=$(cat "$ps/capacity" 2>/dev/null)
  cur=$(cat "$ps/current_now" 2>/dev/null)
  vol=$(cat "$ps/voltage_now" 2>/dev/null)
  tmp=$(cat "$ps/temp" 2>/dev/null)
  echo "  ps=$name driver=${drv:-<none>} type=$type status=$status cap=$cap cur=$cur vol=$vol temp=$tmp"
  ctrls=""
  for k in input_suspend charge_control_limit charge_control_limit_max constant_charge_current_max charge_type charge_enabled night_charging; do
    [ -e "$ps/$k" ] && ctrls="$ctrls $k=$(cat "$ps/$k" 2>/dev/null)"
  done
  [ -n "$ctrls" ] && echo "    controls:$ctrls"
done

echo ""
echo "=== [6] STORAGE (F2FS & UFS 3.1) ==="
echo "data_mount             : $(mount | grep ' on /data ' | head -n 1)"
echo "data_df                : $(df -h /data 2>/dev/null | tail -n 1)"
for f2 in /sys/fs/f2fs/*; do
  [ -d "$f2" ] || continue
  bn=$(basename "$f2")
  [ "$bn" = "features" ] && continue
  echo "f2fs[$bn]: gc_urgent=$(cat "$f2/gc_urgent" 2>/dev/null) atgc=$(cat "$f2/atgc_enabled" 2>/dev/null) discard_gran=$(cat "$f2/discard_granularity" 2>/dev/null) dirty_segs=$(cat "$f2/dirty_segments" 2>/dev/null) free_segs=$(cat "$f2/free_segments" 2>/dev/null) lifetime_write_kb=$(cat "$f2/lifetime_write_kbytes" 2>/dev/null)"
done
if [ -d /sys/block/sda/queue ]; then
  echo "sda.queue: sched=$(cat /sys/block/sda/queue/scheduler 2>/dev/null) ra_kb=$(cat /sys/block/sda/queue/read_ahead_kb 2>/dev/null) nr_req=$(cat /sys/block/sda/queue/nr_requests 2>/dev/null)"
fi
for ufs in /sys/devices/platform/soc/*.ufshc; do
  [ -d "$ufs" ] || continue
  echo "ufs[$(basename "$ufs")]: auto_hibern8=$(cat "$ufs/auto_hibern8" 2>/dev/null) clkscale=$(cat "$ufs/clkscale_enable" 2>/dev/null) rpm_lvl=$(cat "$ufs/rpm_lvl" 2>/dev/null) spm_lvl=$(cat "$ufs/spm_lvl" 2>/dev/null) wb_on=$(cat "$ufs/attributes/wb_on" 2>/dev/null) wb_avail=$(cat "$ufs/attributes/wb_avail_buf" 2>/dev/null) wb_life=$(cat "$ufs/attributes/wb_life_est" 2>/dev/null)"
done

echo ""
echo "=== [7] NETWORK (TCP CC, LIVE QDISC & PROXY HEALTH) ==="
echo "tcp_congestion_control : $(cat /proc/sys/net/ipv4/tcp_congestion_control 2>/dev/null)"
echo "tcp_available_cc       : $(cat /proc/sys/net/ipv4/tcp_available_congestion_control 2>/dev/null)"
echo "default_qdisc          : $(cat /proc/sys/net/core/default_qdisc 2>/dev/null)"
echo "tcp_ecn / tcp_fastopen : $(cat /proc/sys/net/ipv4/tcp_ecn 2>/dev/null) / $(cat /proc/sys/net/ipv4/tcp_fastopen 2>/dev/null)"
echo "--- Active interface qdiscs (wlan/rmnet/tun) ---"
tc qdisc show 2>/dev/null | grep -E 'dev (wlan|rmnet_data0|rmnet_ipa0|tun|mihomo)' | head -n 30 || echo "tc not available"
echo "mihomo_pid_count       : $(pidof mihomo 2>/dev/null | wc -w)"

echo ""
echo "=== [8] RECOVERY, CMDLINE, TRACEFS & BPF ==="
echo "cmdline_flags          : $(cat /proc/cmdline 2>/dev/null | sed -E 's/(serialno|mac|digest|imei|meid|btaddr)=[^ ]+/\1=<redacted>/gi')"
echo "pstore_mount           : $(mount | grep pstore || echo '<not mounted>')"
echo "pstore_files           : $(ls -la /sys/fs/pstore 2>/dev/null | tail -n +2 | tr '\n' '; ')"
echo "ramoops_dmesg          : $(dmesg 2>/dev/null | grep -iE 'pstore|ramoops' | head -n 5 | tr '\n' '; ')"
echo "tracefs_mount          : $(mount | grep -E 'tracefs|debugfs' || echo '<not mounted>')"
TRACE_ROOT=""
[ -d /sys/kernel/tracing/events ] && TRACE_ROOT="/sys/kernel/tracing/events"
[ -z "$TRACE_ROOT" ] && [ -d /sys/kernel/debug/tracing/events ] && TRACE_ROOT="/sys/kernel/debug/tracing/events"
echo "trace_events_root      : ${TRACE_ROOT:-<none>}"
if [ -n "$TRACE_ROOT" ]; then
  for ev in sched/sched_waking binder/binder_transaction vmscan/mm_vmscan_direct_reclaim_begin f2fs/f2fs_gc_begin ufs/ufshcd_command power/suspend_resume power/wakeup_source_activate damon/damon_aggregated; do
    if [ -d "$TRACE_ROOT/$ev" ]; then
      echo "  event $ev : PRESENT"
    else
      echo "  event $ev : ABSENT"
    fi
  done
fi
echo "bpf_jit / unpriv_dis   : $(cat /proc/sys/net/core/bpf_jit_enable 2>/dev/null) / $(cat /proc/sys/kernel/unprivileged_bpf_disabled 2>/dev/null)"
echo "btf_vmlinux            : $([ -e /sys/kernel/btf/vmlinux ] && echo PRESENT || echo ABSENT)"

if [ "$DELTA" -gt 0 ]; then
  echo ""
  echo "=== [DELTA WINDOW: ${DELTA}s LIVE OBSERVATION] ==="
  sleep "$DELTA"
  VM_T1=$(grep -E '^(allocstall|pgscan_|pgsteal_|workingset_refault|pswpin|pswpout|compact_stall)' /proc/vmstat 2>/dev/null)
  TCP_T1=$(awk '/^Tcp:/{if(NR>1) print}' /proc/net/snmp 2>/dev/null | tail -n 1)
  echo "--- vmstat delta (${DELTA}s) ---"
  printf '%s\n' "$VM_T0" | while read -r k v0; do
    v1=$(printf '%s\n' "$VM_T1" | awk -v key="$k" '$1==key {print $2}')
    diff=$(( ${v1:-0} - ${v0:-0} ))
    [ "$diff" -ne 0 ] && printf '  %-28s +%d\n' "$k" "$diff"
  done
  echo "--- TCP OutSegs/RetransSegs snapshot T0 -> T1 ---"
  echo "  T0: $TCP_T0"
  echo "  T1: $TCP_T1"
  echo "--- bus_dcvs T1 snapshot ---"
  for d in /sys/devices/system/cpu/bus_dcvs/DDR/* /sys/devices/system/cpu/bus_dcvs/LLCC/* /sys/devices/system/cpu/bus_dcvs/L3/*; do
    [ -r "$d/cur_freq" ] || continue
    echo "  $(basename "$(dirname "$d")")/$(basename "$d"): cur=$(cat "$d/cur_freq" 2>/dev/null)"
  done | head -n 12
fi
echo ""
echo "BASELINE_COLLECTION=DONE"
'@

$sh = ("DELTA=$DeltaSeconds`n" + $shBody) -replace "`r`n", "`n"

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
$timeoutMs = [Math]::Max(45000, ($DeltaSeconds + 35) * 1000)
if (-not $p.WaitForExit($timeoutMs)) {
    try { $p.Kill() } catch {}
    throw "mayfly-baseline timed out after ${timeoutMs}ms"
}

$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllText($OutFile, $out, $utf8NoBom)
Write-Host "[+] Baseline report written to: $OutFile" -ForegroundColor Green
Write-Output $out
if ($err) { Write-Warning $err }
if ($p.ExitCode -ne 0) { exit $p.ExitCode }
