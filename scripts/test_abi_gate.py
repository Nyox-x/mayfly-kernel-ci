#!/usr/bin/env python3
"""Negative & positive unit tests for scripts/abi_gate.py."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "abi_gate.py")


class AbiGateTests(unittest.TestCase):
    def _run_gate(self, stock_text: str, built_text: str, extra_args: list[str] | None = None):
        with tempfile.TemporaryDirectory() as td:
            stock_p = os.path.join(td, "stock.symvers")
            built_p = os.path.join(td, "built.symvers")
            rep_p = os.path.join(td, "report.txt")
            with open(stock_p, "w", encoding="utf-8", newline="\n") as f:
                f.write(stock_text)
            with open(built_p, "w", encoding="utf-8", newline="\n") as f:
                f.write(built_text)
            cmd = [
                sys.executable,
                SCRIPT,
                "--symvers",
                built_p,
                "--stock-symvers",
                stock_p,
                "--report",
                rep_p,
            ]
            if extra_args:
                cmd.extend(extra_args)
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if os.path.isfile(rep_p):
                with open(rep_p, encoding="utf-8") as rf:
                    report = rf.read()
            else:
                report = ""
            return proc.returncode, proc.stdout, proc.stderr, report

    def test_pass_exact_match(self):
        stock = (
            "0x11111111\tsym_a\tvmlinux\tEXPORT_SYMBOL\n"
            "0x22222222\tsym_b\tvmlinux\tEXPORT_SYMBOL_GPL\n"
        )
        built = stock + "0x33333333\tsym_extra\tdrivers/foo/bar\tEXPORT_SYMBOL\n"
        rc, out, _, rep = self._run_gate(stock, built)
        self.assertEqual(rc, 0, rep)
        self.assertIn("ABI gate PASSED: 2/2 symbols verified", out)
        self.assertIn("vmlinux=2, modules=1", rep)

    def test_fail_crc_drift(self):
        stock = "0x11111111\tsym_a\tvmlinux\tEXPORT_SYMBOL\n"
        built = "0xdeadbeef\tsym_a\tvmlinux\tEXPORT_SYMBOL\n"
        rc, _, err, rep = self._run_gate(stock, built)
        self.assertNotEqual(rc, 0)
        self.assertIn("1 CRC drift(s)", err)
        self.assertIn("sym_a\tours=0xdeadbeef\tstock=0x11111111", rep)

    def test_fail_missing_symbol(self):
        stock = (
            "0x11111111\tsym_a\tvmlinux\tEXPORT_SYMBOL\n"
            "0x22222222\tsym_missing\tvmlinux\tEXPORT_SYMBOL\n"
        )
        built = "0x11111111\tsym_a\tvmlinux\tEXPORT_SYMBOL\n"
        rc, _, err, rep = self._run_gate(stock, built)
        self.assertNotEqual(rc, 0)
        self.assertIn("1 missing symbol(s)", err)
        self.assertIn("sym_missing", rep)

    def test_fail_provider_migration_to_module(self):
        stock = "0x11111111\tsym_moved\tvmlinux\tEXPORT_SYMBOL\n"
        built = "0x11111111\tsym_moved\tdrivers/power/supply/qti_battery_charger\tEXPORT_SYMBOL\n"
        rc, _, err, rep = self._run_gate(stock, built)
        self.assertNotEqual(rc, 0)
        self.assertIn("1 provider mismatch(es)", err)
        self.assertIn("ours=drivers/power/supply/qti_battery_charger\texpected=vmlinux", rep)

    def test_truncated_baseline(self):
        row = "0x11111111\tsym_a\tvmlinux\n"
        rc, _, err, _ = self._run_gate(row, row, ["--expected-count", "2"])
        self.assertNotEqual(rc, 0)
        self.assertIn("expected 2 baseline symbols", err)

    def test_bad_input_never_silently_ignored(self):
        row = "0x11111111\tsym_a\tvmlinux\n"
        for stock, built in [(row + row, row), (row, row + row), (row + "bad\n", row)]:
            with self.subTest(stock=stock, built=built):
                rc, _, _, _ = self._run_gate(stock, built)
                self.assertNotEqual(rc, 0)

    def test_warn_only_exits_zero(self):
        stock = "0x11111111\tsym_a\tvmlinux\tEXPORT_SYMBOL\n"
        built = "0x99999999\tsym_other\tvmlinux\tEXPORT_SYMBOL\n"
        rc, out, _, _ = self._run_gate(stock, built, extra_args=["--warn-only"])
        self.assertEqual(rc, 0)
        self.assertIn("::warning title=ABI gate::", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
