#!/usr/bin/env python3
"""Fail early on a changed device baseline, then check the actual embedded config."""
import argparse
import gzip
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
KMI = ROOT / "configs/mayfly_derpfest17_kmi.symvers"
KMI_SHA = "a5193750b9fb579eda3106247287210d20c75b9f6f127807077c53fd7f3f2550"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def baseline():
    require(sha256(KMI.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == KMI_SHA,
            "KMI reference changed. Revalidate against the target ROM before updating the pin.")


def check_config(raw, qdisc, lto, bbr):
    cfg = set(raw.decode().splitlines())
    required = {"MODVERSIONS", "STACKPROTECTOR_PER_TASK", "IKCONFIG", "CFI_CLANG",
                "ARM64_BTI_KERNEL", "LTO_CLANG_" + lto.upper()}
    if qdisc != "pfifo_fast":
        required.update({"NET_SCH_DEFAULT", "NET_SCH_" + qdisc.upper()})
        require(f'CONFIG_DEFAULT_NET_SCH="{qdisc}"' in cfg, "default qdisc mismatch")
    else:
        require("# CONFIG_NET_SCH_DEFAULT is not set" in cfg, "pfifo_fast fallback not selected")
    if bbr:
        required.update({"TCP_CONG_BBR", "TCP_CONG_CUBIC"})
        require('CONFIG_DEFAULT_TCP_CONG="bbr"' in cfg, "BBR is not the default")
    for key in sorted(required):
        require(f"CONFIG_{key}=y" in cfg, f"missing built-in CONFIG_{key}")


def check_image(image, raw):
    require(image[56:60] == b"ARMd", "bad arm64 Image")
    start = image.index(b"IKCFG_ST\x1f\x8b") + 8
    end = image.index(b"IKCFG_ED", start)
    require(gzip.decompress(image[start:end]) == raw, "Image does not embed built.config")


def check_profile(manifest, raw):
    from mayfly_candidate import ALLOC_SHA, IDLE_SHA, MMAP, MMAP_SHA, check_features
    profile = manifest.get("candidate", "baseline")
    check_features(profile, raw)
    expected = {"binder-alloc": {"binder_alloc_sha256": ALLOC_SHA},
                "s2idle-pending": {"suspend_sha256": IDLE_SHA},
                MMAP: {"suspend_sha256": IDLE_SHA, "filemap_sha256": MMAP_SHA}}.get(profile, {})
    fields = ("binder_alloc_sha256", "suspend_sha256", "binder_sha256",
              "wakeup_sha256", "wakeup_reason_sha256", "filemap_sha256")
    require({k: manifest[k] for k in fields if k in manifest} == expected,
            "candidate source mismatch")
    return profile


def check_package(d, sums):
    """Require exactly one archive of this build with the same raw Image."""
    from zipfile import BadZipFile, ZipFile
    archives = list(d.glob("mayfly-*.zip"))
    require(len(archives) == 1, "missing or ambiguous kernel archive")
    package = archives[0]
    require(sha256(package.read_bytes()).hexdigest() == sums[package.name], "archive checksum")
    try:
        with ZipFile(package) as z:
            require(z.namelist().count("Image") == 1, "missing or ambiguous Image in archive")
            require(z.getinfo("Image").file_size == (d / "Image").stat().st_size and
                    sha256(z.read("Image")).hexdigest() == sums["Image"], "archive Image mismatch")
    except BadZipFile as exc:
        raise ValueError("invalid archive") from exc


def check_release(path):
    d = path.parent
    raw = (d / "built.config").read_bytes()
    manifest = dict(line.split("=", 1) for line in (d / "build-info.txt").read_text().splitlines() if "=" in line)
    sums = {name: digest for digest, name in
            (line.split() for line in (d / "SHA256SUMS.txt").read_text().splitlines() if line)}
    for file in [path, d / "built.config", d / "Module.symvers"]:
        require(sha256(file.read_bytes()).hexdigest() == sums[file.name], f"checksum mismatch: {file.name}")
    profile = check_profile(manifest, raw)
    if "build-info.txt" in sums or profile != "baseline":
        require(sha256((d / "build-info.txt").read_bytes()).hexdigest() == sums["build-info.txt"],
                "manifest checksum mismatch")
    if profile != "baseline":
        from mayfly_candidate import KERNEL, PROOF_FILES, check_image as check_candidate
        expected_qdisc = "pfifo_fast"
        require(manifest["kernel_sha"] == KERNEL[:12] and manifest["default_qdisc"] == expected_qdisc,
                "unexpected candidate source or qdisc")
        require(manifest["ksu_susfs"] == "true" and manifest["localversion"] == "-gki",
                "candidate settings differ")
        for name in ("clear-page.txt", "candidate-diff.sha256", "tcp-layout.txt", "layout-status.txt"):
            require(sha256((d / name).read_bytes()).hexdigest() == sums[name], f"report mismatch: {name}")
        evidence = d / "clear-page.txt"
        if profile in PROOF_FILES:
            evidence = d / PROOF_FILES[profile]
            require(sha256(evidence.read_bytes()).hexdigest() == sums[evidence.name],
                    "linked image report checksum mismatch")
        check_candidate(profile, path, evidence)
        if profile == "reclaim-readaround":
            require(manifest["ksun_sha"] == "4ac6918b1d2c" and
                    manifest["susfs_base_sha"] == "fecbf967f1aa" and
                    manifest["susfs_cherry_picks"] == "c295ff24c310,08cbf196246b,2e6b9936e3ab",
                    "input revisions differ from reference")
            require(sums["built.config"] == "bf41c6bc7b0ceac8a5d090a8371535705b8c9f5f53595c8ca2b75605c22ce7f6",
                    "unexpected config")
            from mayfly_candidate import MMAP_SHA
            proof_lines = (d / "filemap-proof.txt").read_text().splitlines()
            require(len(proof_lines) == 4, "missing or duplicate filemap proof")
            proof = {name: value for value, name in (line.split() for line in proof_lines)}
            require(set(proof) == {"mm/filemap.c", "out/mm/filemap.o", "out/vmlinux",
                                   "out/arch/arm64/boot/Image"} and
                    proof["mm/filemap.c"] == MMAP_SHA and
                    proof["out/arch/arm64/boot/Image"] == sums["Image"] and
                    all(len(digest) == 64 and all(c in "0123456789abcdef" for c in digest)
                        for digest in proof.values()), "filemap build evidence mismatch")
            require("filemap_fault" in (d / "filemap-symbols.txt").read_text(),
                    "missing linked filemap symbol")
            check_package(d, sums)
            for name in ("filemap-symbols.txt", "filemap-proof.txt", "abi-gate.txt", "module-ownership.txt"):
                require(sha256((d / name).read_bytes()).hexdigest() == sums[name],
                        "missing or altered readaround evidence")
    require(manifest["config_sha256"] == sums["built.config"], "manifest config hash mismatch")
    require(manifest["mayfly_fragments"] == "true" and manifest["lto_mode"] == "full",
            "daily use requires mayfly fragments and Full LTO")
    require("# CONFIG_DEBUG_FS is not set" in raw.decode().splitlines(), "require DEBUG_FS=n")
    check_config(raw, manifest["default_qdisc"], "full", True)
    check_image(path.read_bytes(), raw)
    subprocess.run([sys.executable, "-B", str(ROOT / "scripts/abi_gate.py"),
                    "--symvers", str(d / "Module.symvers"), "--stock-symvers", str(KMI),
                    "--expected-count", "2725", "--require-provider", "vmlinux",
                    "--report", str(ROOT / "work/release-abi-gate.txt")], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--baseline", action="store_true")
    choice.add_argument("--release", type=Path)
    choice.add_argument("--config", type=Path)
    parser.add_argument("--image", type=Path)
    parser.add_argument("--qdisc", choices=["fq", "fq_codel", "pfifo_fast"], default="fq")
    parser.add_argument("--lto", choices=["full", "thin"], default="full")
    parser.add_argument("--bbr", choices=["true", "false"], default="true")
    args = parser.parse_args()
    try:
        baseline()
        if args.release:
            check_release(args.release)
        if args.config:
            config = args.config.read_bytes()
            check_config(config, args.qdisc, args.lto, args.bbr == "true")
            if args.image:
                check_image(args.image.read_bytes(), config)
    except (ValueError, KeyError, OSError, EOFError, subprocess.CalledProcessError) as exc:
        sys.exit(f"release gate failed: {exc}")
    print("Requested mayfly checks passed")
