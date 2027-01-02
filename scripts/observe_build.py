"""Host /proc/meminfo (+ optional cgroup v2) resource watchdog for CI builds.

Conservative observation guard thresholds only; triggers do not prove OOM.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import shutil
import signal
import subprocess
import sys
import time

DISK_MIN_MIB = 512.0
MEM_LOW_MIB = 768.0
MEM_LOW_STREAK = 12
SWAP_LOW_MIB = 1024.0
PSI_HIGH_AVG10 = 85.0
GRACE_TIMEOUT_SEC = 12.0
EXIT_PROTECT = 86
EXIT_MEASURE_ERR = 87


@dataclass(frozen=True)
class Sample:
    mem_avail_mib: float
    swap_free_mib: float
    swap_total_mib: float
    disk_free_mib: float
    psi_full_avg10: float | None = None
    cg_mem_mib: float | None = None
    cg_oom_kill: int | None = None


def _read_meminfo() -> tuple[float, float, float]:
    vals: dict[str, float] = {}
    with open("/proc/meminfo", encoding="ascii") as f:
        for line in f:
            key, _, rest = line.partition(":")
            if key in ("MemAvailable", "SwapFree", "SwapTotal"):
                vals[key] = float(rest.split()[0]) / 1024.0
    return vals["MemAvailable"], vals["SwapFree"], vals["SwapTotal"]


def _read_psi() -> float | None:
    try:
        with open("/proc/pressure/memory", encoding="ascii") as f:
            for line in f:
                if line.startswith("full "):
                    for tok in line.split():
                        if tok.startswith("avg10="):
                            return float(tok.split("=", 1)[1])
    except (OSError, ValueError):
        pass
    return None


def _read_cgroup() -> tuple[float | None, int | None]:
    try:
        rel = None
        with open("/proc/self/cgroup", encoding="ascii") as f:
            for line in f:
                if line.startswith("0::"):
                    rel = line.strip().split("::", 1)[1].lstrip("/")
                    break
        if rel is None or '..' in rel.split('/'):
            return None, None
        base = os.path.join("/sys/fs/cgroup", rel) if rel else "/sys/fs/cgroup"
        with open(os.path.join(base, "memory.current"), encoding="ascii") as f:
            cg_mem = float(f.read().strip()) / (1024.0 * 1024.0)
        cg_oomk = None
        with open(os.path.join(base, "memory.events"), encoding="ascii") as f:
            for line in f:
                k, _, v = line.partition(" ")
                if k == "oom_kill":
                    cg_oomk = int(v.strip())
                    break
        return cg_mem, cg_oomk
    except (OSError, ValueError):
        return None, None


def sample() -> Sample:
    mem_avail, swap_free, swap_total = _read_meminfo()
    disk_free = shutil.disk_usage(".").free / (1024.0 * 1024.0)
    psi = _read_psi()
    cg_mem, cg_oomk = _read_cgroup()
    return Sample(mem_avail, swap_free, swap_total, disk_free, psi, cg_mem, cg_oomk)


def _decision(s: Sample, streak: int):
    pressure = s.swap_free_mib < SWAP_LOW_MIB or (
        s.psi_full_avg10 is not None and s.psi_full_avg10 >= PSI_HIGH_AVG10
    )
    streak = streak + 1 if s.mem_avail_mib < MEM_LOW_MIB and pressure else 0
    if s.disk_free_mib < DISK_MIN_MIB:
        return streak, "disk_low"
    if streak >= MEM_LOW_STREAK:
        return streak, "mem_pressure"
    return streak, None


def _stop(proc):
    # This session leader is our unreaped child. Never address an existing process group.
    if proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        # Don't reap the group leader until after signalling. A descendant may ignore TERM.
        deadline = time.monotonic() + GRACE_TIMEOUT_SEC
        while time.monotonic() < deadline:
            if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                break
            time.sleep(0.1)
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=3)


def _phase():
    # Milestones from a fresh out/ tree only. No log strings, paths or command lines.
    for file, name in (("arch/arm64/boot/Image", "image"), ("vmlinux", "linked"),
                       ("vmlinux.symvers", "modpost"), ("vmlinux.o", "lto_object")):
        if (Path("out") / file).is_file():
            return name
    return "before_link_output"


def _fmt(v):
    return "-" if v is None else f"{v:.1f}"


def run(command: list[str], period: float = 5.0) -> int:
    if not command or period <= 0:
        return 2
    start = time.monotonic()
    proc = None
    n = streak = 0
    minimum = [float("inf")] * 3
    initial_oom = last_oom = None
    reason, rc = "sample_error", EXIT_MEASURE_ERR
    try:
        while True:
            s = sample()
            n += 1
            minimum = [min(a, b) for a, b in zip(minimum, (s.mem_avail_mib, s.swap_free_mib, s.disk_free_mib))]
            if n == 1:
                initial_oom = s.cg_oom_kill
            last_oom = s.cg_oom_kill
            streak, guard = _decision(s, streak)
            if n == 1 or n % 6 == 0 or streak or guard:
                print(f"[build-sample] t={int(time.monotonic()-start)} stage={_phase()} "
                      f"available_mib={s.mem_avail_mib:.0f} swap_free_mib={s.swap_free_mib:.0f} "
                      f"swap_total_mib={s.swap_total_mib:.0f} disk_free_mib={s.disk_free_mib:.0f} "
                      f"full_avg10={_fmt(s.psi_full_avg10)} cgroup_mib={_fmt(s.cg_mem_mib)} "
                      f"oom_kill={_fmt(last_oom)} streak={streak}", flush=True)
            if proc is not None and proc.poll() is not None:
                rc, reason = proc.returncode, "make_exit"
                break
            if guard:
                reason, rc = guard, EXIT_PROTECT
                break
            if proc is None:
                proc = subprocess.Popen(command, start_new_session=True)
            try:
                rc = proc.wait(timeout=period)
                reason = "make_exit"
                break
            except subprocess.TimeoutExpired:
                continue
    except (OSError, ValueError, IndexError, KeyError):
        reason, rc = "probe_or_launch_error", EXIT_MEASURE_ERR
    except KeyboardInterrupt:
        reason, rc = "interrupted", 130
    finally:
        if proc is not None and proc.returncode is None:
            _stop(proc)
    try:
        last_oom = _read_cgroup()[1] if initial_oom is not None else None
    except OSError:
        last_oom = None
    delta = last_oom - initial_oom if initial_oom is not None and last_oom is not None else None
    code = rc if rc >= 0 else 128 - rc
    minima = ",".join(f"{v:.0f}" for v in minimum) if n else "-"
    print(f"[build-end] reason={reason} rc={code} samples={n} "
          f"min_available_swap_disk_mib={minima} cgroup_oom_kill_change={_fmt(delta)}", flush=True)
    return code


if __name__ == "__main__":
    def handle_term(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, handle_term)
    raise SystemExit(run(sys.argv[2:]) if sys.argv[1:2] == ["--"] else 2)
