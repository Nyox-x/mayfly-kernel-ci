#!/usr/bin/env python3
"""Numeric KMI ABI Gate for Android 12 5.10 GKI kernels.

Compares built Module.symvers CRCs against the stock libabigail XML
(android/abi_gki_aarch64.xml). Exits non-zero if any stock KMI symbol drifts.
"""

import argparse
import os
import re
import sys


def load_symvers(path: str) -> dict[str, int]:
    if not os.path.isfile(path):
        sys.exit(f"ERROR: symvers file not found at {path}")
    syms: dict[str, int] = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split("\t")
            if len(parts) >= 2 and parts[0].startswith("0x"):
                syms[parts[1]] = int(parts[0], 16)
    return syms


def load_stock_xml(path: str) -> dict[str, int]:
    if not os.path.isfile(path):
        sys.exit(f"ERROR: Stock ABI XML not found at {path}")
    syms: dict[str, int] = {}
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
                    syms[nm.group(1)] = int(cm.group(1), 16)
    return syms


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symvers", required=True)
    grp = ap.add_mutually_exclusive_group(required=True)
    grp.add_argument("--stock-xml", help="libabigail XML baseline")
    grp.add_argument("--stock-symvers", help="Module.symvers / extracted vendor_dlkm CRC baseline")
    ap.add_argument("--report", required=True)
    ap.add_argument("--warn-only", action="store_true")
    args = ap.parse_args()

    ours = load_symvers(args.symvers)
    if args.stock_symvers:
        stock = load_symvers(args.stock_symvers)
        baseline_label = f"symvers ({args.stock_symvers})"
    else:
        stock = load_stock_xml(args.stock_xml)
        baseline_label = f"xml ({args.stock_xml})"

    if not stock:
        sys.exit(f"ERROR: parsed 0 symbols from baseline {baseline_label}")

    common = sorted(set(ours.keys()) & set(stock.keys()))
    drifted = [(s, ours[s], stock[s]) for s in common if ours[s] != stock[s]]
    missing_from_ours = sorted(set(stock.keys()) - set(ours.keys()))

    os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
    lines = [
        "Xiaomi 12S (mayfly) 5.10 GKI KMI ABI Gate Report",
        "================================================",
        f"Baseline source:         {baseline_label}",
        f"Baseline symbols:        {len(stock)}",
        f"Built symvers symbols:   {len(ours)}",
        f"Compared symbols:        {len(common)}",
        f"CRC drifted symbols:     {len(drifted)}",
        f"Missing baseline syms:   {len(missing_from_ours)}",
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
        lines.append(f"Missing symbols (first 30 of {len(missing_from_ours)}):")
        for s in missing_from_ours[:30]:
            lines.append(f"  {s}")

    report_text = "\n".join(lines) + "\n"
    with open(args.report, "w", encoding="utf-8", newline="\n") as f:
        f.write(report_text)

    print(report_text)

    if drifted:
        msg = f"ABI gate FAILED: {len(drifted)} symbol(s) drifted from stock KMI!"
        if args.warn_only:
            print(f"::warning title=ABI drift::{msg}")
        else:
            print(f"::error title=ABI drift::{msg}", file=sys.stderr)
            sys.exit(1)
    else:
        print(f"ABI gate PASSED: {len(common)} symbols compared, 0 CRC drift.")


if __name__ == "__main__":
    main()
