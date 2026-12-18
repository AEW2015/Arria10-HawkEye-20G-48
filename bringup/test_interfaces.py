"""Exercise PCIe and SFP+ setup, verification and cleanup without hardware."""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

if __package__:
    from . import interfaces as api
else:
    import interfaces as api


def link_log(native=False, gen=3, width=8):
    lines = ["Info: Running Quartus Prime Signal Tap"]
    for i in range(30):
        ready = "dlup=1 out_of_reset=1" if native else f"alive={i % 2}"
        lines.append(f"PCIE sample={i:02d} PERST_N=1 L0=1 GEN3={int(gen == 3)} {ready} "
                     f"pipe_rate={gen} width={width} LTSSM=0x0F")
    lines += ["PCIE_L0_SAMPLES 30/30", "Info: Quartus Prime Signal Tap was successful. 0 errors, 0 warnings"]
    return "\n".join(lines)


class Interfaces(unittest.TestCase):
    def test_link_profiles(self):
        for native in (True, False):
            for width in (1, 2, 4, 8):
                log = link_log(native, width=width)
                self.assertEqual(api.parse_link(log, native), {
                    "samples": 30, "generation": 3, "width": width, "signature": "0x48455043"})
                self.assertRaises(ValueError, api.parse_link, log, not native)
            log = link_log(native, gen=2, width=1)
            self.assertRaises(ValueError, api.parse_link, log, native)
            self.assertEqual(api.parse_link(log, native, "gen2x1")["generation"], 2)

    def test_bad_or_incomplete_link(self):
        log = link_log(True)
        for before, after in (("width=8", "width=4"), ("PERST_N=1", "PERST_N=0"),
                              ("pipe_rate=3", "pipe_rate=2"), ("out_of_reset=1", "out_of_reset=0"),
                              ("sample=29", "sample=28"), ("dlup=1", "dlup=0"),
                              ("L0=1", "L0=0"), ("30/30", "1/30"), ("0 errors", "3 errors")):
            self.assertRaises(ValueError, api.parse_link, log.replace(before, after, 1), True)
        for text in ("", log + "\n" + log, link_log(True, width=3), log + "\nError: failed"):
            self.assertRaises(ValueError, api.parse_link, text, True)
        self.assertRaises(ValueError, api.parse_link, log, True, "gen3x4")

    def test_requires_explicit_load(self):
        for argv in (["sfp"], ["pcie-native"], ["sfp", "--link", "gen3", "--replace-sram"]):
            with patch.object(sys, "argv", ["interfaces.py", *argv]), contextlib.redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, api.main)

    def cli(self, name, code=0):
        argv = ["interfaces.py", name, "--replace-sram", "--json"]
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(api.main(), code)
        return json.loads(out.getvalue())

    def test_hash_before_programming(self):
        with patch.object(Path, "read_bytes", return_value=b"corrupt"), patch.object(api.hw, "reserve") as lock:
            self.assertIn("SHA-256", self.cli("pcie-dma", 2)["problem"])
            lock.assert_not_called()

    @contextlib.contextmanager
    def simulated(self, name):
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(Path, "read_bytes", return_value=b"SOF"))
            stack.enter_context(patch.dict(api.SOF_SHA256, {name: hashlib.sha256(b"SOF").hexdigest()}))
            stack.enter_context(patch.object(api.shutil, "which", return_value="/example"))
            stack.enter_context(patch.object(api.hw, "run", return_value="loader version"))
            stack.enter_context(patch.object(api.hw, "reserve", return_value=contextlib.nullcontext(7)))
            yield stack.enter_context(patch.object(api.ddr_test, "program_locked", return_value=("1-2", 3)))

    def test_cli_pcie(self):
        for name in ("pcie-pio", "pcie-dma", "pcie-native"):
            native = name == "pcie-native"
            with self.simulated(name) as program, patch.object(
                    api.ddr_test, "quartus_stp", return_value=link_log(native)) as stp:
                report = self.cli(name)
                self.assertEqual(report["link_actual"], "gen3x8")
                self.assertEqual(report["sof_sha256"], api.SOF_SHA256[name])
                self.assertEqual(program.call_count, 1)
                stp.assert_called_once_with(api.ddr_test.PROJECTS / "pcie_probe/read_link.tcl",
                                            ["native"] if native else [], ("1-2", 3), 7)

    def test_sfp_calibration_and_restore(self):
        log = (Path(__file__).parent / "captures/sfp.txt").read_text()
        for bad_read, bad_restore in ((False, False), (True, False), (False, True)):
            stages = []

            @contextlib.contextmanager
            def clocks(name, selected, fd):
                self.assertEqual((name, selected, fd), ("sfp", ("1-2", 3), 7))
                self.assertEqual(program.call_count, 1)
                stages.append("clocks ready")

                def read():
                    self.assertEqual(program.call_count, 2)
                    stages.append("read")
                    return log.replace("50/50", "49/50") if bad_read else log

                yield read
                stages.append("restore")
                if bad_restore:
                    raise api.hw.CheckFailed("Clock restore failed")

            dirty = bad_read or bad_restore
            with self.simulated("sfp") as program, patch.object(api.ddr_test, "preflight"), \
                    patch.object(api.ddr_test, "clock_profile", clocks):
                report = self.cli("sfp", int(dirty))
            self.assertEqual(stages, ["clocks ready", "read", "restore"])
            self.assertEqual(report["status"], "FAIL" if dirty else "PASS")
            if not dirty:
                self.assertTrue(report["clock_restored"])
                self.assertEqual(report["measurements"]["good"], 50)
            if bad_restore:
                self.assertFalse(report["clock_restored"])
                self.assertIn("restore failed", report["problem"])


if __name__ == "__main__":
    unittest.main()
