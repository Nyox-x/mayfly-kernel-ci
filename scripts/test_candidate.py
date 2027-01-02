import hashlib, tempfile, unittest
from pathlib import Path
from mayfly_candidate import IDLE_SHA, ALLOC_SHA, IDLE_MARKER, ALLOC_MARKER, check_image, prepare
from mayfly_candidate import MMAP, MMAP_SHA, MMAP_PATCH, ROOT, normalized
from release_gate import check_package, check_profile

REQUIRED = (
    b"CONFIG_PRINTK=y", b"CONFIG_SUSPEND=y", b"CONFIG_SUSPEND_FREEZER=y",
    b"CONFIG_PM_SLEEP=y", b"CONFIG_ANDROID_BINDER_IPC=y",
    b"# CONFIG_ACPI is not set", b"# CONFIG_HIBERNATION is not set",
)
RAW = b"\n".join(REQUIRED) + b"\n"
MANIFESTS = {
    "baseline": {"candidate": "baseline"}, "stock-control": {"candidate": "stock-control"},
    "binder-alloc": {"candidate": "binder-alloc", "binder_alloc_sha256": ALLOC_SHA},
    "s2idle-pending": {"candidate": "s2idle-pending", "suspend_sha256": IDLE_SHA},
}

class TestCandidate(unittest.TestCase):
    def _pair(self, td, name, data, ev=None):
        img, evp = Path(td) / f"{name}.img", Path(td) / f"{name}.sha256"
        img.write_bytes(data)
        evp.write_bytes((f"{hashlib.sha256(data).hexdigest()}\n" if ev is None else ev).encode("utf-8"))
        return img, evp

    def test_profile_valid_and_prepare(self):
        for name, manifest in MANIFESTS.items():
            with self.subTest(candidate=name):
                self.assertEqual(check_profile(manifest, b"" if name == "baseline" else RAW), name)
        self.assertEqual(prepare(Path("."), "baseline"), "baseline")

    def test_readaround_manifest(self):
        pair = {"candidate": MMAP, "filemap_sha256": MMAP_SHA, "suspend_sha256": IDLE_SHA}
        self.assertEqual(check_profile(pair, RAW), MMAP)
        for field in ("suspend_sha256", "filemap_sha256"):
            with self.assertRaises(ValueError):
                check_profile({**pair, field: "c" * 64}, RAW)
        with self.assertRaises(ValueError):
            check_profile({**pair, "candidate": "s2idle-pending"}, RAW)

    def test_archive_image(self):
        from zipfile import ZipFile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            z = root / "mayfly-test.zip"
            (root / "Image").write_bytes(b"verified")
            sums = {"Image": hashlib.sha256(b"verified").hexdigest()}
            for name, content in (("Image", b"verified"), ("Image", b"mismatch"), ("other", b"verified")):
                with ZipFile(z, "w") as f:
                    f.writestr(name, content)
                sums[z.name] = hashlib.sha256(z.read_bytes()).hexdigest()
                if name == "Image" and content == b"verified":
                    check_package(root, sums)
                else:
                    with self.assertRaises(ValueError):
                        check_package(root, sums)

    def test_readaround_source(self):
        patch = normalized(ROOT / "patches/reclaim-readaround.patch")
        self.assertEqual(hashlib.sha256(patch).hexdigest(), MMAP_PATCH)
        self.assertTrue(patch.startswith(b"--- a/mm/filemap.c\n+++ b/mm/filemap.c\n"))
        self.assertEqual(patch.count(b"\n+++ "), 1)

    def test_profile_rejects(self):
        bad = (
            {"candidate": "binder-alloc"},
            {"candidate": "binder-alloc", "binder_alloc_sha256": "0" * 64},
            {**MANIFESTS["binder-alloc"], "suspend_sha256": IDLE_SHA},
            {"candidate": "s2idle-pending"},
            {"candidate": "s2idle-pending", "suspend_sha256": "0" * 64},
            {**MANIFESTS["s2idle-pending"], "binder_alloc_sha256": ALLOC_SHA},
            {"candidate": "stock-control", "binder_alloc_sha256": ALLOC_SHA},
            {"candidate": "stock-control", "suspend_sha256": IDLE_SHA},
        )
        for manifest in bad:
            with self.subTest(manifest=manifest), self.assertRaises(ValueError):
                check_profile(manifest, RAW)
        for drop in REQUIRED:
            raw = b"\n".join(line for line in REQUIRED if line != drop) + b"\n"
            for name in ("stock-control", "binder-alloc", "s2idle-pending"):
                with self.subTest(candidate=name, drop=drop), self.assertRaises(ValueError):
                    check_profile(MANIFESTS[name], raw)

    def test_image_and_evidence(self):
        good = {"stock-control": b"ok", "binder-alloc": b"x" + ALLOC_MARKER + b"y", "s2idle-pending": b"x" + IDLE_MARKER + b"y"}
        bad = {
            "stock-control": (ALLOC_MARKER, IDLE_MARKER),
            "binder-alloc": (b"no", IDLE_MARKER, ALLOC_MARKER + IDLE_MARKER),
            "s2idle-pending": (b"no", ALLOC_MARKER, ALLOC_MARKER + IDLE_MARKER),
        }
        with tempfile.TemporaryDirectory() as td:
            for name, data in good.items():
                prof = check_profile(MANIFESTS[name], RAW)
                with self.subTest(ok=name):
                    check_image(prof, *self._pair(td, f"ok-{name}", data))
                for i, bdata in enumerate(bad[name]):
                    with self.subTest(img=name, i=i), self.assertRaises(ValueError):
                        check_image(prof, *self._pair(td, f"b-{name}-{i}", bdata))
                for tag, bev in (("w", "0" * 64 + "\n"), ("nl", hashlib.sha256(data).hexdigest()), ("e", "")):
                    with self.subTest(ev=name, tag=tag), self.assertRaises(ValueError):
                        check_image(prof, *self._pair(td, f"e-{name}-{tag}", data, bev))

if __name__ == "__main__": unittest.main()
