"""Test SVF preparation with a shortened, synthetic configuration vector."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import prepare_images as p, programmers
else:
    import prepare_images as p
    import programmers


class Preparation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.raw = Path(temp.name) / "raw"
        self.raw.mkdir()
        self.out = self.raw.parent / "images"
        self.src = self.raw / "clock.svf"
        self.codes = {name: pair[0] for name, pair in p.IMAGES.items()}
        digest = hashlib.sha256(b"1234ABCD").hexdigest()
        for change in (patch.object(p, "CONFIG_BITS", 32),
                       patch.object(p, "IMAGES", {k: (v, digest) for k, v in self.codes.items()})):
            change.start()
            self.addCleanup(change.stop)

    def raw_text(self, name="clock"):
        code = self.codes[name]
        metadata = ["!Copyright (C) 2026", "!Quartus Prime SVF converter 26.3",
                    f"!Device #1: 10AX048E4 - /private/{name}.sof today",
                    f'!NOTE "USERCODE" "{code}";', f'!NOTE "CHECKSUM" "{code}";']
        return "\n".join(metadata + p.BEFORE + ["SDR 32 TDI (1234\n\tABCD);"] + p.AFTER + [""])

    def test_normalizes_source_and_wraps_exact_configuration(self):
        self.src.write_text(self.raw_text())
        result = p.prepare(self.src, "clock").decode("ascii").splitlines()
        self.assertIn("!Device #1: 10AX048E4", result)
        self.assertNotIn("/private", str(result))
        commands = [line for line in result if not line.startswith("!")]
        self.assertEqual(commands, p.START + p.BEFORE + ["SDR 32 TDI (1234ABCD);"] + p.AFTER + p.END)
        self.assertIn("02E240DD", commands[1])

    def test_rejects_wrong_metadata_vector_sequence_or_status(self):
        for old, new in [
            ("!Copyright", "!Removed"), ("10AX048E4", "10AX048E2"),
            ("!Device", "!Device #2: 10AX048E4\n!Device"), ("26.3", "25.1"),
            ('"USERCODE"', '"OTHER"'), ('"CHECKSUM"', '"OTHER"'),
            ("1234", "ABCF"), ("1234", "123"), ("SDR 32", "SDR 64"),
            ("STATE IDLE;", "STATE IDLE;\nSIR 10 TDI (123);"),
            ("SDR 2034", "SDR 2035"), ("RUNTEST 512 TCK;", "RUNTEST 128 TCK;"),
        ]:
            with self.subTest(change=(old, new)):
                self.src.write_text(self.raw_text().replace(old, new))
                with self.assertRaises(ValueError):
                    p.prepare(self.src, "clock")
        self.src.write_text(self.raw_text("native"))
        with self.assertRaises(ValueError):
            p.prepare(self.src, "clock")

    def test_legacy_cli_and_all_designs(self):
        self.assertEqual(set(p.IMAGES), set(programmers.DESIGNS))
        for name in p.IMAGES:
            (self.raw / f"{name}.svf").write_text(self.raw_text(name))
        with patch("builtins.print"):
            for paths, designs in [([self.src, self.raw / "native.svf"], ("clock", "native")),
                                   ([self.raw], programmers.DESIGNS)]:
                with patch.object(sys, "argv", ["prepare_images.py", *map(str, paths), str(self.out)]):
                    p.main()
                self.assertEqual({s.stem for s in self.out.glob("*.svf")}, set(designs))
                for name in designs:
                    data = (self.out / f"{name}.svf").read_text()
                    self.assertIn(f'!NOTE "USERCODE" "{self.codes[name]}";', data)


if __name__ == "__main__":
    unittest.main()
