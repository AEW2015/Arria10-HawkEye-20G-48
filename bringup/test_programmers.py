"""Discovery and filename tests. No real tool or hardware access."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import programmers as p
else:
    import programmers as p


class TestProgrammers(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.first = self.root / "path one"
        self.runtime = self.root / "runtime"
        self.bin = self.runtime / "bin"
        self.altera = self.runtime / "altera/quartus/bin"
        self.scope = patch.dict(os.environ, PATH=str(self.first))
        self.scope.start()
        self.addCleanup(self.scope.stop)
        self.version = self.start(patch.object(p.subprocess, "run", side_effect=self.probe))
        self.answer = self.start(patch("builtins.input", side_effect=AssertionError("unexpected prompt")))
        self.start(patch("builtins.print"))
        self.start(patch.object(p, "RUNTIME", self.runtime))

    def start(self, scoped):
        self.addCleanup(scoped.stop)
        return scoped.start()

    def tool(self, directory, name, executable=True):
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / name
        path.touch()
        path.chmod(0o700 if executable else 0o600)
        return path

    def probe(self, cmd, **kwargs):
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertGreater(kwargs["timeout"], 0)
        name = Path(cmd[0]).name
        versions = {"openFPGALoader": ("-V", "openFPGALoader v0.13.1\n"),
                    "quartus_pgm": ("--version", "Quartus Prime Programmer\nVersion 25.1std.0 Build 1129\n")}
        flag, version = versions[name]
        self.assertEqual(cmd[1:], [flag])
        return subprocess.CompletedProcess(cmd, 0, stdout=version)

    def test_both_always_ask_and_preserve_symlinks(self):
        self.tool(self.first, "openFPGALoader")
        self.tool(self.bin, "openFPGALoader")
        wrapper = self.tool(self.bin, "quartus_farm")
        for name in ("quartus_pgm", "jtagconfig", "quartus_stp"):
            (self.bin / name).symlink_to(wrapper)
            self.tool(self.altera, name)
        self.answer.side_effect = ["wrong", "1", "2", "QuArTuS", "openFPGALoader", "quartus_pgm"]
        for loader, ext in (("quartus", ".sof"), ("openFPGALoader", ".svf"),
                            ("quartus", ".sof"), ("openFPGALoader", ".svf"), ("quartus", ".sof")):
            config = p.choose()
            self.assertEqual(config["preferred"], loader)
            self.assertEqual(config["paths"]["openFPGALoader"], str(self.first / "openFPGALoader"))
            self.assertEqual(config["paths"]["quartus_pgm"], str(self.bin / "quartus_pgm"))
            self.assertEqual(os.environ["PATH"], str(self.first))
            for name in p.DESIGNS:
                self.assertEqual(p.select(config, name), name + ext)
        self.assertEqual(self.answer.call_count, 6)
        self.assertEqual(self.version.call_count, 10)
        p.apply(json.loads(json.dumps(config, sort_keys=True)))
        for name, value in config["paths"].items():
            self.assertEqual(shutil.which(name), value)
        previous = os.environ["PATH"]
        p.apply(config)
        self.assertEqual(os.environ["PATH"], previous)

    def test_only_quartus(self):
        path = self.tool(self.altera, "quartus_pgm")
        self.assertEqual(p.choose(), {"preferred": "quartus", "paths": {"quartus_pgm": str(path)}})
        self.answer.assert_not_called()

    def test_only_open_loader(self):
        self.tool(self.first, "quartus_pgm", executable=False)
        self.tool(self.first, "jtagconfig")
        self.tool(self.bin, "openFPGALoader")
        choice = p.choose()
        self.assertEqual(choice["preferred"], "openFPGALoader")
        self.assertEqual(p.select(choice, "ddr2400t"), "ddr2400t.svf")
        self.answer.assert_not_called()
        self.assertEqual(self.version.call_count, 1)

    def test_manual_file_or_directory(self):
        manual = self.root / "my kit"
        other = self.tool(manual, "other")
        self.tool(manual, "jtagconfig")
        loader = self.tool(manual, "quartus_pgm")
        self.answer.side_effect = [str(other), str(loader), str(manual), "2"]
        choice = p.choose()
        self.assertEqual(choice["paths"]["jtagconfig"], str(manual / "jtagconfig"))
        self.assertEqual(choice["preferred"], "quartus")
        self.tool(manual, "openFPGALoader")
        self.assertEqual(p.choose()["preferred"], "openFPGALoader")
        self.assertEqual(self.version.call_count, 3)

    def test_bad_versions_fall_through_and_cancel(self):
        self.tool(self.first, "openFPGALoader")
        self.tool(self.bin, "openFPGALoader")
        self.tool(self.altera, "quartus_pgm")
        self.version.side_effect = [subprocess.TimeoutExpired([], 15),
                                    subprocess.CompletedProcess([], 1, "openFPGALoader v0.13.1"),
                                    subprocess.CompletedProcess([], 0, "Unrelated 1.2")]
        self.answer.side_effect = [""]
        with self.assertRaisesRegex(RuntimeError, "Cancelled"):
            p.choose()

    def test_reject_stale_and_conflicting_choices(self):
        for folder in [self.first, self.bin]:
            for tool in p.LOADERS.values():
                self.tool(folder, tool)
        cfg = {"preferred": "quartus", "paths": {
            "quartus_pgm": str(self.bin / "quartus_pgm"),
            "openFPGALoader": str(self.first / "openFPGALoader")}}
        with self.assertRaisesRegex(RuntimeError, "Conflicting"):
            p.apply(cfg)
        self.assertEqual(os.environ["PATH"], str(self.first))
        with self.assertRaises(ValueError):
            p.select(cfg, "fake")
        cfg["paths"]["quartus_pgm"] = str(self.root / "missing/quartus_pgm")
        with self.assertRaisesRegex(ValueError, "Unavailable"):
            p.apply(cfg)
        del cfg["paths"]["quartus_pgm"]
        with self.assertRaises(ValueError):
            p.select(cfg, "clock")


if __name__ == "__main__":
    unittest.main()
