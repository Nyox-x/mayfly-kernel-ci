#!/usr/bin/env python3
"""Strict KMI ABI & Deployment Compatibility Gate for Xiaomi 12S (mayfly) 5.10 GKI.

Verifies built Module.symvers against either:
  - real device vendor_dlkm symvers baseline (--stock-symvers), or
  - libabigail XML baseline (--stock-xml).

Fails non-zero (unless --warn-only) on ANY of:
  1. CRC drift for any baseline symbol
  2. Missing baseline symbol from built Module.symvers
  3. Provider mismatch (e.g., a required vmlinux symbol migrated into an undeployed .ko)
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from typing import Dict, Optional, Tuple

# symbol -> (crc, provider) where provider is e.g. "vmlinux" or None if unknown
SymTable = Dict[str, Tuple[int, Optional[str]]]


def load_symvers(path: str, *, strict: bool = False) -> SymTable:
    if not os.path.isfile(path):
        sys.exit(f"ERROR: symvers file not found at {path}")
    syms: SymTable = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for number, line in enumerate(f, 1):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split("\t")
            if len(parts) < 2:
                parts = s.split()
            if strict:
                if len(parts) < 2 or not re.fullmatch(r"0x[0-9a-fA-F]{8}", parts[0]) or not parts[1].strip():
                    sys.exit(f"ERROR: invalid symvers row {path}:{number}")
                if parts[1] in syms:
                    sys.exit(f"ERROR: duplicate symbol {parts[1]} at {path}:{number}")
            if len(parts) >= 2 and parts[0].startswith("0x"):
                crc = int(parts[0], 16)
                provider = parts[2].strip() if len(parts) >= 3 and parts[2].strip() else None
                syms[parts[1]] = (crc, provider)
    return syms


def load_stock_xml(path: str) -> SymTable:
    if not os.path.isfile(path):
        sys.exit(f"ERROR: Stock ABI XML not found at {path}")
    syms: SymTable = {}
    tag_re = re.compile(r"<elf-symbol\b([^>]*)>")
    name_re = re.compile(r"name=['\"]([^'\"]+)['\"]")
    crc_re = re.compile(r"crc=['\"](0x[0-9a-fA-F]+)['\"]")
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if "<elf-symbol" not in line:
                continue
            for m in tag_re.finditer(line):
                attrs = m.group(1)
                nm = name_re.search(attrs)
                cm = crc_re.search(attrs)
                if nm and cm:
                    syms[nm.group(1)] = (int(cm.group(1), 16), None)
    return syms


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symvers", required=True, help="Built kernel Module.symvers")
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument("--stock-xml", help="libabigail XML baseline")
    grp.add_argument("--stock-symvers", help="Module.symvers / extracted vendor_dlkm CRC baseline")
    ap.add_argument(
        "--require-provider",
        default=None,
        help="Override required symbol provider (e.g. 'vmlinux'). Defaults to each baseline row's provider when set.",
    )
    ap.add_argument("--expected-count", type=int, help="Required number of distinct baseline symbols")
    ap.add_argument("--report", required=True, help="Output report file path")
    ap.add_argument("--warn-only", action="store_true", help="Report failures as warnings and exit 0")
    args = ap.parse_args()

    ours = load_symvers(args.symvers, strict=True)
    if args.stock_symvers:
        stock = load_symvers(args.stock_symvers, strict=True)
        baseline_label = f"symvers ({args.stock_symvers})"
    else:
        stock = load_stock_xml(args.stock_xml)
        baseline_label = f"xml ({args.stock_xml})"

    if not stock:
        sys.exit(f"ERROR: parsed 0 symbols from baseline {baseline_label}")

    if args.expected_count is not None and len(stock) != args.expected_count:
        sys.exit(f"ERROR: expected {args.expected_count} baseline symbols, parsed {len(stock)}")

    common = sorted(set(ours.keys()) & set(stock.keys()))
    drifted = []
    wrong_provider = []
    for s in common:
        our_crc, our_prov = ours[s]
        st_crc, st_prov = stock[s]
        if our_crc != st_crc:
            drifted.append((s, our_crc, st_crc))
        expected_prov = args.require_provider if args.require_provider is not None else st_prov
        if expected_prov is not None and our_prov != expected_prov:
            wrong_provider.append((s, our_prov or "<none>", expected_prov))

    missing_from_ours = sorted(set(stock.keys()) - set(ours.keys()))
    vmlinux_count = sum(1 for _, prov in ours.values() if prov == "vmlinux")
    module_count = len(ours) - vmlinux_count

    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    lines = [
        "Xiaomi 12S (mayfly) 5.10 GKI KMI ABI Gate Report",
        "================================================",
        f"Baseline source:          {baseline_label}",
        f"Baseline symbols:         {len(stock)}",
        f"Built symvers symbols:    {len(ours)} (vmlinux={vmlinux_count}, modules={module_count})",
        f"Compared symbols:         {len(common)}",
        f"CRC drifted symbols:      {len(drifted)}",
        f"Missing baseline syms:    {len(missing_from_ours)}",
        f"Provider mismatch syms:   {len(wrong_provider)}",
        "",
    ]
    if drifted:
        lines.append("Drifting symbols (symbol | ours | stock):")
        for s, o, st in drifted[:100]:
            lines.append(f"  {s}\tours=0x{o:08x}\tstock=0x{st:08x}")
        if len(drifted) > 100:
            lines.append(f"  ... and {len(drifted) - 100} more")
    if missing_from_ours:
        lines.append("")
        lines.append(f"Missing symbols (first 50 of {len(missing_from_ours)}):")
        for s in missing_from_ours[:50]:
            lines.append(f"  {s}")
    if wrong_provider:
        lines.append("")
        lines.append(f"Provider mismatch symbols (first 50 of {len(wrong_provider)}):")
        for s, op, ep in wrong_provider[:50]:
            lines.append(f"  {s}\tours={op}\texpected={ep}")

    report_text = "\n".join(lines) + "\n"
    with open(args.report, "w", encoding="utf-8", newline="\n") as f:
        f.write(report_text)

    print(report_text)

    failures = []
    if drifted:
        failures.append(f"{len(drifted)} CRC drift(s)")
    if missing_from_ours:
        failures.append(f"{len(missing_from_ours)} missing symbol(s)")
    if wrong_provider:
        failures.append(f"{len(wrong_provider)} provider mismatch(es)")

    if failures:
        msg = "ABI gate FAILED: " + ", ".join(failures) + "!"
        if args.warn_only:
            print(f"::warning title=ABI gate::{msg}")
        else:
            print(f"::error title=ABI gate::{msg}", file=sys.stderr)
            sys.exit(1)
    else:
        print(
            f"ABI gate PASSED: {len(common)}/{len(stock)} symbols verified "
            "(0 CRC drift, 0 missing, 0 provider mismatch)."
        )


if __name__ == "__main__":
    main()
