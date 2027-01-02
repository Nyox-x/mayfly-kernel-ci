#!/usr/bin/env python3
"""Check and apply the opt-in mayfly A/B candidate before the expensive build."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
import os
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
KERNEL = "c8a438af4960ec4e41c6d5f6eb442f5d2d0cd1f0"
MMAP = "reclaim-readaround"
FILEMAP = "mm/filemap.c"
MMAP_BASE = "0ea1f149625997386f092b0d5f55b4fbfee0ae9c599653c1e25a1d0ccac33757"
MMAP_SHA = "bf86acbc74e5cb1596786878337fcea73326ee88ace5fc6d8a5d72fe4df750a8"
MMAP_PATCH = "582548a54a4200d08f1b47018068db554dba9e8f81ad350080d8fdba4898dc83"
PROFILES = ("baseline", "stock-control", "binder-alloc", "s2idle-pending", MMAP)
WAKEUP = "drivers/base/power/wakeup.c"
WAKEUP_ORIGINAL = "53106ef41a790a27cd9822fe8a24b98c520981274a7e378f3ccbaeb461452380"
BINDER = "drivers/android/binder.c"
ALLOC = "drivers/android/binder_alloc.c"
BINDER_ORIGINAL = "1c9c7dbe1dcfd3cc7654e8333b95de725cab85cca439fe2a63126627cf125bbc"
ALLOC_ORIGINAL = "a1cab0dce740cbe581ebbebb821f955aa197a8fdcc5aa71fac49749f783233d5"
WAKEUP_REASON = "kernel/power/wakeup_reason.c"
ORIGINAL = {
    "arch/arm64/lib/clear_page.S": "505f589c75be98cfbaf0479f6b58a6c66515ab2a4995266f8c33fb90f43df530",
    "kernel/power/power.h": "31f3127327e1258d82f6cc086dd1995607bbf366aeaec97a561e071b80f29b13",
    "kernel/power/suspend.c": "3f4b102723e5b805b50ab2a85b3bfb5090d433ee2415d0a1ea1aa31eb855df79",
    WAKEUP: WAKEUP_ORIGINAL,
    BINDER: BINDER_ORIGINAL,
    ALLOC: ALLOC_ORIGINAL,
}
TIMING_ORIGINAL = "cfa29f3ae8d4683d4dc396d9ff390b50ccd0bcb2589324680f0e84860427cd83"
ALLOC_SHA = "ea7150aefb3b3bf1036ee6788bbe6d18db96ba82ab27d751a1571605f438c30b"
ALLOC_MARKER = b"failed to alloc new buffer struct (split preallocation)"
IDLE_SHA = "11b97aedd3e2b93fd4734ca6fa7fa23034f62cd66a735b8c08f37674c1816d45"
IDLE_MARKER = b"Wakeup pending before device suspend"
FREEZER_ORIGINAL = "ca7e837a7e0693008c9f8dd77714f95e915ca7fe2f6736a59da57784bb6fee18"
ORIGINAL[WAKEUP_REASON] = TIMING_ORIGINAL
ORIGINAL["kernel/power/process.c"] = FREEZER_ORIGINAL
TESTS = {
    "binder-alloc": (ALLOC, ALLOC_SHA, "binder-alloc.patch", ALLOC_MARKER),
    "s2idle-pending": ("kernel/power/suspend.c", IDLE_SHA, "s2idle-pending.patch", IDLE_MARKER),
}
PROOF_FILES = {name: f"{name}-image.txt" for name in PROFILES if name != "baseline"}
PATCHES = {
    "binder-alloc.patch": "8943802ade1351a7afff08edf04689e68d995c091f1f6e7533d13cce4989b96e",
    "s2idle-pending.patch": "9deb1d6315e8a32641ebcce86a1cd8c3ad28cefe152ce3194514d3d79b11a920",
}


def check_features(profile, raw):
    if profile not in PROFILES:
        raise ValueError("unknown profile")
    if profile == "baseline":
        return
    cfg = set(raw.decode().splitlines())
    required = {"CONFIG_SUSPEND=y", "CONFIG_SUSPEND_FREEZER=y", "CONFIG_PM_SLEEP=y",
                "CONFIG_PRINTK=y", "CONFIG_ANDROID_BINDER_IPC=y", "# CONFIG_ACPI is not set",
                "# CONFIG_HIBERNATION is not set"}
    if not required <= cfg or {"CONFIG_ACPI=y", "CONFIG_HIBERNATION=y"} & cfg:
        raise ValueError("unexpected mayfly Binder or PM configuration")


def normalized(path):
    return path.read_bytes().replace(b"\r\n", b"\n")


def inputs(source, profile):
    target, result, _, _ = TESTS.get(profile, (None,) * 4)
    for name, base in ORIGINAL.items():
        f = source / name
        valid = (base, result) if name == target else (base,)
        if f.is_symlink() or not f.is_file() or sha256(normalized(f)).hexdigest() not in valid:
            raise ValueError(f"unreviewed {name} for {profile}")


def readaround(source, write):
    # The reference build includes the s2idle early return. Validate both
    # source states before changing anything in the disposable checkout.
    reference = prepare(source, "s2idle-pending")
    path = source / FILEMAP
    patch = normalized(ROOT / "patches/reclaim-readaround.patch")
    if sha256(patch).hexdigest() != MMAP_PATCH or path.is_symlink():
        raise ValueError("readaround patch or path changed")
    data = normalized(path)
    digest = sha256(data).hexdigest()
    if digest == MMAP_SHA and reference == "already applied":
        return "already applied"
    if digest != MMAP_BASE or reference != "dry run passed":
        raise ValueError("unexpected or partially applied kernel candidate")
    with tempfile.TemporaryDirectory() as td:
        staged = Path(td) / FILEMAP
        staged.parent.mkdir(parents=True)
        staged.write_bytes(data)
        subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--whitespace=error-all", "-"],
                       cwd=td, input=patch, check=True)
        result = staged.read_bytes()
    if sha256(result).hexdigest() != MMAP_SHA:
        raise ValueError("wrong readaround output")
    if write:
        if normalized(path) != data:
            raise ValueError("filemap changed during preflight")
        prepare(source, "s2idle-pending", True)
        path.write_bytes(result)
    return "applied" if write else "dry run passed"


def prepare(source, profile, write=False):
    if profile == MMAP:
        return readaround(source, write)
    if profile == "baseline":
        return "baseline"
    if profile not in PROFILES:
        raise ValueError("unknown profile")
    inputs(source, profile)
    if profile == "stock-control":
        return "already applied"
    name, expected, patch, _ = TESTS[profile]
    path = source / name
    material = normalized(ROOT / "patches" / patch)
    if sha256(material).hexdigest() != PATCHES[patch]:
        raise ValueError(f"patch changed: {patch}")
    original = normalized(path)
    if sha256(original).hexdigest() == expected:
        return "already applied"
    with tempfile.TemporaryDirectory() as td:
        staged = Path(td) / name
        staged.parent.mkdir(parents=True)
        staged.write_bytes(original)
        subprocess.run(["git", "-c", "core.autocrlf=false", "apply", "--whitespace=error-all", "-"],
                       cwd=td, input=material, check=True)
        data = staged.read_bytes()
        if sha256(data).hexdigest() != expected:
            raise ValueError(f"unexpected patched {name}")
        if write:
            inputs(source, profile)
            if normalized(path) != original:
                raise ValueError("source changed during preflight")
            path.write_bytes(data)
    return "applied" if write else "dry run passed"


def linked_proof(out, profile):
    """Tie Image to the checked ELF without requiring new exported symbols."""
    elf = out / "vmlinux"
    nm = subprocess.check_output(["llvm-nm", "--defined-only", elf], text=True)
    if re.search(r"\b(?:binder_cmd_stats|prepare_boot_offset)(?:\.(?:llvm\.)?\d+)*$", nm, re.M):
        raise ValueError("mixed experiments")
    with tempfile.TemporaryDirectory() as td:
        binary = Path(td) / "Image"
        subprocess.run(["llvm-objcopy", "-O", "binary", "-R", ".note", "-R", ".note.gnu.build-id",
                        "-R", ".comment", "-S", elf, binary], check=True)
        return sha256(binary.read_bytes()).hexdigest() + "\n"


def check_image(profile, image, evidence):
    if profile == "baseline":
        return
    if profile not in PROOF_FILES:
        raise ValueError("unknown profile")
    data = image.read_bytes()
    if b"mayfly_sleep" in data or b"cycles=%llu entries=%llu entered=%llu slept=%llu " in data:
        raise ValueError("mixed sleep experiment")
    if profile == MMAP and sha256(data).hexdigest() == "1b2daf58acc1e64093eb8d59a40ffd0ec8bd34f67180701cfa72d862449593a7":
        raise ValueError("reference Image cannot be used as the readaround candidate")
    reference = "s2idle-pending" if profile == MMAP else profile
    for selected, (_, _, _, marker) in TESTS.items():
        if (marker in data) != (selected == reference):
            raise ValueError(f"unexpected {selected} marker")
    if not evidence.is_file() or evidence.read_text() != sha256(data).hexdigest() + "\n":
        raise ValueError("Image lost its link to the checked ELF")


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("profile", choices=PROFILES)
    cli.add_argument("source", type=Path)
    group = cli.add_mutually_exclusive_group()
    group.add_argument("--apply", action="store_true", help="CI disposable checkout only")
    group.add_argument("--post-build", action="store_true")
    args = cli.parse_args()
    if args.post_build:
        if args.profile != "baseline" and prepare(args.source, args.profile) != "already applied":
            cli.error("candidate source does not match the selected profile")
        if args.profile != "baseline":
            check_features(args.profile, (args.source/"out/.config").read_bytes())
        out = args.source / "out"
        evidence = out / "System.map"
        if args.profile in PROOF_FILES:
            evidence = out / PROOF_FILES[args.profile]
            evidence.write_text(linked_proof(out, args.profile), encoding="ascii")
        check_image(args.profile, out / "arch/arm64/boot/Image", evidence)
        print("Candidate Image checks complete:", args.profile)
    else:
        if args.apply and args.profile != "baseline":
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=args.source, text=True).strip()
            if head != KERNEL or os.getenv("GITHUB_ACTIONS") != "true":
                cli.error("only the pinned CI checkout may be modified")
        print(args.profile, prepare(args.source, args.profile, args.apply))
