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
        self.output = self.start(patch("builtins.print"))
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

    def test_both_auto_select_open_loader_and_preserve_symlinks(self):
        loader = self.tool(self.first, "openFPGALoader")
        self.tool(self.bin, "openFPGALoader")
        wrapper = self.tool(self.bin, "quartus_farm")
        for name in ("quartus_pgm", "jtagconfig", "quartus_stp"):
            (self.bin / name).symlink_to(wrapper)
            self.tool(self.altera, name)
        config = p.choose()
        self.assertEqual(config["preferred"], "openFPGALoader")
        self.assertEqual(config["paths"]["openFPGALoader"], str(loader))
        self.assertEqual(config["paths"]["quartus_pgm"], str(self.bin / "quartus_pgm"))
        self.assertEqual(os.environ["PATH"], str(self.first))
        self.assertEqual(self.version.call_count, 2)
        self.output.assert_any_call(f"Found openFPGALoader 0.13.1 at {loader}")
        self.output.assert_any_call(f"Found quartus_pgm 25.1std.0 at {self.bin / 'quartus_pgm'}")
        self.output.assert_any_call(f"Selected openFPGALoader at {loader} for programming.")
        self.assertEqual(p.choose("  ", "")["preferred"], "openFPGALoader")
        self.answer.assert_not_called()
        p.apply(json.loads(json.dumps(config, sort_keys=True)))
        for name, value in config["paths"].items():
            self.assertEqual(shutil.which(name), value)
        previous = os.environ["PATH"]
        p.apply(config)
        self.assertEqual(os.environ["PATH"], previous)

    def test_explicit_programmer_name(self):
        for tool in p.LOADERS.values():
            self.tool(self.first, tool)
        for name, preferred, ext in [("1", "quartus", ".sof"), ("QuArTuS", "quartus", ".sof"),
                                     ("quartus_pgm", "quartus", ".sof"), ("2", "openFPGALoader", ".svf"),
                                     ("openFPGALoader", "openFPGALoader", ".svf")]:
            config = p.choose(preferred=name)
            self.assertEqual(config["preferred"], preferred)
            for design in p.DESIGNS:
                self.assertEqual(p.select(config, design), design + ext)
        self.answer.assert_not_called()

    def test_explicit_path_beats_path_search(self):
        for folder in (self.first, self.bin):
            for name in p.TOOLS:
                self.tool(folder, name)
        explicit = p.choose(tool_path=self.bin / "quartus_pgm")
        self.assertEqual(explicit["preferred"], "quartus")
        self.assertEqual(p.choose(tool_path=str(self.bin))["preferred"], "openFPGALoader")
        choice = p.choose("Quartus", self.bin)
        self.assertEqual(choice["preferred"], "quartus")
        self.assertEqual(os.environ["PATH"], str(self.first))
        p.apply(choice)
        for name in p.TOOLS:
            self.assertEqual(shutil.which(name), str(self.bin / name))
        self.answer.assert_not_called()

    def test_no_silent_fallback_for_invalid_overrides(self):
        loader = self.tool(self.first, "openFPGALoader")
        with self.assertRaises(ValueError):
            p.choose("unsupported")
        with self.assertRaises(ValueError):
            p.choose("quartus")
        with self.assertRaises(ValueError):
            p.choose("quartus", loader)
        with self.assertRaises(ValueError):
            p.choose(tool_path=self.root / "missing" / "openFPGALoader")
        self.answer.assert_not_called()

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
        self.answer.side_effect = [str(other), str(loader), str(manual)]
        choice = p.choose()
        self.assertEqual(choice["paths"]["jtagconfig"], str(manual / "jtagconfig"))
        self.assertEqual(choice["preferred"], "quartus")
        self.tool(manual, "openFPGALoader")
        self.assertEqual(p.choose()["preferred"], "openFPGALoader")
        self.assertEqual(self.version.call_count, 3)
        self.assertEqual(self.answer.call_count, 3)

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
