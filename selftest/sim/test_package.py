"""Exercise the actual release launcher and SVF guards on short synthetic vectors."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import package as kit


class TestRelease(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.raw = self.root / "raw.svf"
        self.data = "\n".join([
            "!Copyright Test", "!Quartus Prime SVF converter 26.3",
            "!Device #1: 10AX048E4 - /private/path/raw.sof",
            '!NOTE "USERCODE" "11223344";', '!NOTE "CHECKSUM" "11223344";',
            *kit.BEFORE, "SDR 32 TDI (ABCD\n\t5678);", *kit.AFTER, ""])
        size = patch.object(kit, "CONFIG_BITS", 32)
        size.start()
        self.addCleanup(size.stop)

    def test_single_release(self):
        self.raw.write_text(self.data)
        dest = self.root / "dist"
        with redirect_stdout(StringIO()):
            kit.package(self.raw, dest)
        with ZipFile(dest / "HawkEye-Selftest.zip") as outer:
            self.assertEqual(sorted(outer.namelist()), ["check.pyz", "expected-output.txt", "hawkeye.svf"])
            expected = outer.read("expected-output.txt").decode("utf-8")
            self.assertEqual(expected, (kit.HERE / "expected-output.txt").read_text())
            for line in ("PASS  CLK", "PASS  DDR A", "PASS  DDR B", "PASS  PCIe",
                         "WARNING  Linux", "python3 check.pyz --status"):
                self.assertIn(line, expected)
            for name in outer.namelist():
                self.assertEqual(outer.read(name), (dest / name).read_bytes())
        image = (dest / "hawkeye.svf").read_bytes()
        self.assertNotIn(b"/private/", image)
        self.assertIn(b"ABCD5678", image)
        self.assertEqual(image.count(b"SIR 10 TDI (002);"), 1)
        with ZipFile(dest / "check.pyz") as app:
            label = app.read("image_info.py")
            self.assertIn(sha256(image).hexdigest().encode(), label)
            self.assertIn(b"11223344", label)
        result = subprocess.run([sys.executable, "-I", str(dest / "check.pyz"), "--help"],
                                capture_output=True, text=True, check=True, cwd=self.root)
        self.assertIn("overwrites", result.stdout)

    def test_reject_incorrect_or_extra_program_commands(self):
        for old, new in (("10AX048E4", "10AX115"), ("11223344", "153B8566"),
                         ('CHECKSUM" "1', 'CHECKSUM" "0'), ("ABCD", "ABCG"),
                         ("SDR 32", "SDR 16"), ("TRST ABSENT;", "TRST ABSENT;\nTRST ON;"),
                         ("SIR 10 TDI (003);", ""), ("RUNTEST 120 TCK;", "RUNTEST 2 TCK;")):
            with self.subTest(change=old), self.assertRaises(ValueError):
                self.raw.write_text(self.data.replace(old, new))
                kit.normalize(self.raw)


if __name__ == "__main__":
    unittest.main()
