#!/usr/bin/env python3
"""Minimal, idempotent SUSFS compatibility fixups for Android 12 5.10 LTS kernels.

Usage:
  python3 scripts/susfs_fixups.py pre <kernel_dir>
  python3 scripts/susfs_fixups.py post <kernel_dir>
"""

import os
import re
import sys


def fix_susfs_c(kernel_dir: str) -> None:
    susfs_c = os.path.join(kernel_dir, "fs", "susfs.c")
    fs_h = os.path.join(kernel_dir, "include", "linux", "fs.h")
    if not os.path.isfile(susfs_c):
        sys.exit(f"ERROR: {susfs_c} not found")

    src = open(susfs_c, encoding="utf-8").read()
    changed = False

    # 1. Mark credential helpers __maybe_unused so -Werror never trips on unused-function
    replacements = [
        (
            "static struct cred *susfs_switch_to_ksu_domain(void) {",
            "static struct cred * __maybe_unused susfs_switch_to_ksu_domain(void) {",
        ),
        (
            "static void susfs_restore_creds(struct cred *orig_cred) {",
            "static void __maybe_unused susfs_restore_creds(struct cred *orig_cred) {",
        ),
    ]
    for old, new in replacements:
        if old in src and new not in src:
            src = src.replace(old, new, 1)
            changed = True
            print(f"[susfs_fixups] applied __maybe_unused: {old[:45]}...")

    # 2. 5.10 kernels predate i_user_ns(); rewrite calls to &init_user_ns when absent
    fs_h_src = open(fs_h, encoding="utf-8").read() if os.path.isfile(fs_h) else ""
    if "i_user_ns" not in fs_h_src and "i_user_ns(" in src:
        new_src, count = re.subn(r"i_user_ns\([^)]+\)", "&init_user_ns", src)
        if count > 0:
            src = new_src
            changed = True
            print(f"[susfs_fixups] rewrote {count} i_user_ns(...) call(s) -> &init_user_ns")
        if "i_user_ns(" in src:
            sys.exit("ERROR: i_user_ns() still present in fs/susfs.c after rewrite")

    if changed:
        with open(susfs_c, "w", encoding="utf-8", newline="\n") as f:
            f.write(src)
    else:
        print("[susfs_fixups] fs/susfs.c needed no pre-patch changes")


def fix_post_patch(kernel_dir: str) -> None:
    # 1. VMA_PAD_START fallback for trees without pgsize_migration.h
    task_mmu = os.path.join(kernel_dir, "fs", "proc", "task_mmu.c")
    if os.path.isfile(task_mmu):
        src = open(task_mmu, encoding="utf-8").read()
        if (
            "VMA_PAD_START(" in src
            and "pgsize_migration" not in src
            and "define VMA_PAD_START" not in src
        ):
            lines = src.splitlines(keepends=True)
            lines.insert(
                1,
                "#ifndef VMA_PAD_START\n#define VMA_PAD_START(vma) ((vma)->vm_end)\n#endif\n",
            )
            with open(task_mmu, "w", encoding="utf-8", newline="\n") as f:
                f.writelines(lines)
            print("[susfs_fixups] added VMA_PAD_START fallback to fs/proc/task_mmu.c")

    # 2. Ensure fanotify_fdinfo arity matches SUSFS 3-arg show_fdinfo if CONFIG_FANOTIFY=y
    fdinfo = os.path.join(kernel_dir, "fs", "notify", "fdinfo.c")
    if os.path.isfile(fdinfo):
        src = open(fdinfo, encoding="utf-8").read()
        if "void (*show)(struct seq_file *m, struct fsnotify_mark *mark, struct file *file)" in src:
            old_sig = "static void fanotify_fdinfo(struct seq_file *m, struct fsnotify_mark *mark)"
            new_sig = (
                "static void fanotify_fdinfo(struct seq_file *m, struct fsnotify_mark *mark, "
                "struct file *file)"
            )
            if old_sig in src:
                src = src.replace(old_sig, new_sig, 1)
                with open(fdinfo, "w", encoding="utf-8", newline="\n") as f:
                    f.write(src)
                print("[susfs_fixups] fixed fanotify_fdinfo() 3-arg arity in fs/notify/fdinfo.c")


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] not in ("pre", "post"):
        sys.exit("Usage: susfs_fixups.py <pre|post> <kernel_dir>")
    phase, kernel_dir = sys.argv[1], sys.argv[2]
    if phase == "pre":
        fix_susfs_c(kernel_dir)
    else:
        fix_post_patch(kernel_dir)


if __name__ == "__main__":
    main()
