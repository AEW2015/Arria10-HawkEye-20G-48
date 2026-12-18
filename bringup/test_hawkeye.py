"""Offline regression tests. No FPGA, loader or privileges required."""
import argparse
import contextlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import hawkeye as hw
else:
    import hawkeye as hw

DETECT = "empty\nindex 0:\n\tidcode   0x2e240dd\n\ttype HawkEye\n\tirlength 10\n"
X1 = "TDO value 007E2F isn't the one expected: 00007F0F\nCannot proceed because of error(s) at line D"


class Bringup(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(hw.time, "sleep"))
        self.stack.enter_context(patch.object(Path, "home", return_value=self.directory))
        self.stack.enter_context(patch.object(hw, "USB", self.directory / "usb"))
        self.stack.enter_context(patch.object(hw, "IMAGES", self.directory))
        self.usb("1-2")
        self.files = []

    def usb(self, port, product="6001"):
        directory = hw.USB / port
        directory.mkdir(parents=True)
        for key, value in [("idVendor", "09fb"), ("idProduct", product), ("devnum", "2")]:
            (directory / key).write_text(value)

    def loader(self, args, **kwargs):
        if args[-1] == "-V":
            output = "openFPGALoader v0.13.1"
        elif args[-1] == "--detect":
            output = DETECT
        else:
            self.assertEqual(args[:-1], [*hw.LOADER, "--index-chain", "0"])
            self.files.append(Path(args[-1]).read_text())
            output = "end of SVF file"
        return subprocess.CompletedProcess(args, 0, output)

    def run_check(self, profile=None):
        report = {"passed": []}
        with patch.object(subprocess, "run", side_effect=self.loader), contextlib.redirect_stderr(io.StringIO()):
            hw.check(argparse.Namespace(load=profile, check_native=False, link=None), report)
        return report

    def test_single_tap(self):
        hw.identify(DETECT)
        for output in ("", "index 0:", DETECT * 2, DETECT + "index 1:", DETECT.replace("2e24", "2e25")):
            with self.assertRaises(hw.CheckFailed):
                hw.identify(output)

    def test_default_is_bypass_only(self):
        self.usb("1-3", "6010")
        self.assertEqual(len(self.run_check()["passed"]), 1)
        self.assertEqual(self.files, [hw.bypass()])
        instructions = re.findall(r"^SIR .*$", self.files[0], re.M)
        self.assertEqual(instructions, ["SIR 10 TDI (3FF) TDO (001) MASK (003);"])
        self.assertIn("TDO (4B4AB4B4)", self.files[0])
        self.assertIn("TDO (B4B54B4A)", self.files[0])

    def test_contention_and_hold(self):
        with hw.reserve(), self.assertRaises(OSError):
            self.run_check()
        (Path.home() / ".cache/quartus-jtag/arria10.payload-hold").touch()
        with self.assertRaises(OSError):
            self.run_check()
        self.assertFalse(self.files)

    def test_ambiguous_and_changed_cable(self):
        with self.assertRaises(OSError):
            hw.play("test.svf", ("1-2", 42))
        self.usb("1-4")
        with self.assertRaises(OSError):
            self.run_check()
        self.assertFalse(self.files)

    def test_missing_or_corrupt_image(self):
        with self.assertRaises(OSError):
            self.run_check("clock")
        (self.directory / "clock.svf").write_text("corrupt")
        with self.assertRaises(OSError):
            self.run_check("clock")
        self.assertFalse(self.files)

    def test_refuse_unacknowledged_programming(self):
        for options in (["--load", "clock"], ["--replace-sram"], ["--load", "clock", "--replace"]):
            with patch.object(sys, "argv", ["hawkeye.py"] + options), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as err:
                    hw.main()
                self.assertEqual(err.exception.code, 2)

    def test_reject_incomplete_and_error_output(self):
        for code, output in [(0, ""), (0, "Error opening svf file"), (1, "end of SVF file"),
                             (0, "problem -1 written 64\nend of SVF file")]:
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], code, output)):
                with self.assertRaises(hw.CheckFailed):
                    hw.play("test.svf", hw.cable())

    def test_broken_chain_prevents_loading(self):
        with patch.object(hw, "image", return_value=b"test image"):
            with patch.object(hw, "identify", side_effect=hw.CheckFailed("wrong chip")):
                with self.assertRaises(hw.CheckFailed):
                    self.run_check("clock")
        self.assertEqual(self.files, [])

    def test_native_monitor_never_reloads(self):
        with patch.object(sys, "argv", ["hawkeye.py", "--check-native", "--json"]), \
                patch.object(subprocess, "run", side_effect=self.loader), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(hw.main(), 0)
        report = json.loads(out.getvalue())
        self.assertEqual((report["status"], report["link_actual"]), ("PASS", "gen3x8"))
        self.assertEqual(self.files, [hw.bypass(), hw.functional("native", samples=1), hw.functional("native")])
        self.assertIn("TDO (15407939)", self.files[1])

    def test_auto_narrow_gen3(self):
        def loader(cmd, **opts):
            result = self.loader(cmd, **opts)
            if self.files and self.files[-1] == hw.functional("native", samples=1):
                return subprocess.CompletedProcess(cmd, 1, X1.replace("7E2F", status))
            return result

        for lanes, status in ((1, "7E2F"), (2, "7E4F"), (4, "7E8F")):
            for extra in ([], ["--json"]):
                self.check_narrow_cli(loader, lanes, status, extra)

    def check_narrow_cli(self, loader, lanes, status, extra):
        self.files.clear()
        with patch.object(sys, "argv", ["hawkeye.py", "--check-native", *extra]), \
                patch.object(subprocess, "run", side_effect=loader), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(hw.main(), 0)
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn("error", out.getvalue().lower())
        if extra:
            report = json.loads(out.getvalue())
            self.assertEqual((report["link_target"], report["link_actual"]), ("gen3", f"gen3x{lanes}"))
            self.assertEqual(report["status"], "PASS")
            self.assertNotIn("problem", report)
        else:
            self.assertIn(f"PASS  Native PCIe monitor, gen3x{lanes} L0, 30/30 samples", out.getvalue())
        self.assertEqual(self.files[-1].count(f"TDO (0000{status}) MASK (FFFFFFFF)"), 30)

    def test_probe_never_hides_other_failures(self):
        for msg in (X1.replace("7E2F", "7E6F"), X1.replace("7F0F", "7939"),
                    "Error reading USB\n" + X1, X1 + "\ntimeout", "missing response"):
            with patch.object(hw, "play", side_effect=[None, hw.CheckFailed("openFPGALoader exit 1\n" + msg)]) as play, \
                    patch.object(hw, "run", return_value=DETECT), self.assertRaises(hw.CheckFailed):
                hw.check_locked("native", None, {"passed": []}, 0)
            self.assertEqual(play.call_count, 2)

    def test_link_must_remain_stable(self):
        mismatch = hw.CheckFailed("openFPGALoader exit 1\n" + X1)
        for probe in (None, mismatch):
            with patch.object(hw, "play", side_effect=[None, probe, mismatch]) as play, \
                    patch.object(hw, "run", return_value=DETECT), self.assertRaises(hw.CheckFailed):
                hw.check_locked("native", None, {"passed": []}, 0)
            self.assertEqual(play.call_count, 3)

    def test_pi_link_targets(self):
        for target, status in (("gen2x1", "6C2F"), ("gen3x1", "7E2F"), ("gen3x2", "7E4F"), ("gen3x4", "7E8F"), ("gen3x8", "7F0F")):
            self.files.clear()
            args = ["hawkeye.py", "--check-native", "--link", target, "--json"]
            with patch.object(sys, "argv", args), patch.object(subprocess, "run", side_effect=self.loader), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(hw.main(), 0)
            self.assertEqual(json.loads(out.getvalue())["link_target"], target)
            self.assertEqual(self.files[-1].count(f"TDO (0000{status}) MASK (FFFFFFFF)"), 30)

    def test_link_needs_native(self):
        with patch.object(sys, "argv", ["hawkeye.py", "--link", "gen2x1"]), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as err:
            hw.main()
        self.assertEqual(err.exception.code, 2)

    def test_failure_after_load(self):
        args = ["hawkeye.py", "--load", "clock", "--replace-sram", "--json"]
        with patch.object(sys, "argv", args), patch.object(hw, "image", return_value=b"test image"), \
                patch.object(subprocess, "run", side_effect=self.loader), \
                patch.object(hw, "play", side_effect=[None, None, hw.CheckFailed("wrong USERCODE")]), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(hw.main(), 1)
        report = json.loads(out.getvalue())
        self.assertEqual(report["status"], "FAIL")
        self.assertIn("SRAM may have changed", report["problem"])
        self.assertEqual(len(report["passed"]), 2)

    def test_timeout(self):
        with patch.object(sys, "argv", ["hawkeye.py", "--json"]), \
                patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("loader", 20)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(hw.main(), 2)
        self.assertEqual(json.loads(out.getvalue())["status"], "ERROR")

    def test_load_then_function(self):
        for profile in ("clock", "native"):
            self.files.clear()
            (self.directory / f"{profile}.svf").write_bytes(b"test image")
            with patch.dict(hw.SHA256, {profile: hw.hashlib.sha256(b"test image").hexdigest()}):
                self.assertEqual(len(self.run_check(profile)["passed"]), 3)
            probe = [hw.functional("native", samples=1)] if profile == "native" else []
            self.assertEqual(self.files, [hw.bypass(), "test image", *probe, hw.functional(profile)])
        clock = hw.functional("clock")
        self.assertEqual(clock.count("TDI (00007102)"), 2)
        self.assertIn("TDO (00010026)", clock)
        self.assertIn("TDO (00000026)", clock)
        self.assertEqual(hw.functional("native").count("TDO (00007F0F)"), 30)


if __name__ == "__main__":
    unittest.main()
