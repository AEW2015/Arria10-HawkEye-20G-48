"""Offline tests for check.py and its openFPGALoader diagnostic parser."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT.parent / "bringup")]
import check

FAIL = check.hw.CheckFailed
FRAME = ("TDO value A3A1A2A6 isn't the one expected: FFFFFFFF\n"
         "Cannot proceed because of error(s) at line D")
# Status, flags, Gray MiB counters, link, low halves of the 78,125 edge counts.
GOOD = {1: 0x3126, 2: 0xE5E5, 3: 0x1800, 4: 0x6000, 5: 0x7E2F,
        6: 12589, 7: 12589, 8: 0x2D12, 9: 0x4567, 10: 0x0123,
        11: 0xCDEF, 12: 0x89AB, 13: 0x5A, 14: 0xEC04, 15: 0x2A63}


def monitor(*samples):
    stream = iter(samples)
    values = {}

    def read(ir):
        if ir == 1:
            values.update(GOOD)
            values.update(next(stream))
        return values[ir]

    cable = Mock()
    cable.read.side_effect = read
    return cable


class TestRegisterChecks(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(check, "say"))
        stack.enter_context(patch.object(check.time, "sleep"))

    def test_gray_progress_and_split_fields(self):
        for value in range(16385):
            self.assertEqual(check.binary(value ^ (value >> 1)), value)
        # Exercise each bank's separate high bits across the 16-bit boundary.
        sample = check.snapshot(monitor({1: 0x9126, 3: 0x8000, 4: 0x8000, 6: 0xFFFF, 7: 0}))
        self.assertEqual(sample["banks"]["A"]["verified_mib"], 65536)
        self.assertEqual(sample["banks"]["B"]["verified_mib"], 65535)
        self.assertEqual(sample["banks"]["A"]["reference_hz"], 65535 * 2560)
        self.assertEqual(sample["banks"]["B"]["reference_hz"], 65536 * 2560)

    def test_full_coverage_requires_positive_comparisons(self):
        cable = monitor({2: 0xE1E1, 3: 0, 4: 1}, {2: 0xE5E1, 4: 0x3000}, {})
        record = {}
        check.check_memory(cable, record)
        for name, size in (("A", 4096), ("B", 16384)):
            self.assertEqual(record["banks"][name],
                             dict(verified_mib=size, reference_hz=200000000, flags=0xE5))
        cable.confirm.assert_has_calls([call(1, 0x3126), call(2, 0xE5E5),
                                       call(3, 0x1800), call(4, 0x6000)])
        cable = monitor({})
        cable.confirm.side_effect = FAIL("status changed")
        with self.assertRaises(FAIL):
            check.check_memory(cable, {})

    def test_clock_flags_and_failure_details(self):
        for ctl in (0x3226, 0x3125):
            with self.assertRaisesRegex(FAIL, "step 45, error 0x12"):
                check.check_memory(monitor({1: ctl}), {})
        for bank, shift, address, words in (("A", 8, 0x01234567, 0x5A), ("B", 0, 0x89ABCDEF, 0x2A63EC04)):
            for bit in (2, 8, 16):
                record = {}
                with self.subTest(bank=bank, bit=bit), self.assertRaisesRegex(FAIL, "DDR " + bank):
                    check.check_memory(monitor({2: 0xE5E5 | (bit << shift)}), record)
                self.assertEqual(record["banks"][bank]["failed_address"], address)
                self.assertEqual(record["banks"][bank]["failed_words"], words)

    def test_partial_stale_or_inconsistent_results(self):
        for sample in ({1: 0x3026}, {2: 0xE1E5}, {2: 0xE5E1}, {2: 0xC5E5}, {3: 0}, {4: 1},
                       {3: 0x1801}, {4: 0x6001}, {6: 500}, {7: 15000}):
            with self.subTest(sample=sample), self.assertRaises(FAIL):
                check.check_memory(monitor(sample), {}, timeout=0)
        for second in ({2: 0xE1E1, 3: 0}, {2: 0xE1E1, 4: 0}, {2: 0xE1C1}):
            with self.subTest(second=second), self.assertRaises(FAIL):
                check.check_memory(monitor({2: 0xE1E1, 3: 1, 4: 1}, second, {}), {})

    def test_other_bank_completes_after_failure(self):
        cable = monitor({2: 0xE9E1, 4: 5}, {2: 0xE9E5})
        record = {}
        with self.assertRaisesRegex(FAIL, "DDR A data mismatch"):
            check.check_memory(cable, record)
        self.assertEqual(record["banks"]["B"]["verified_mib"], 16384)
        cable.confirm_masked.assert_called_with(2, 0xE5E5, 0xFF)
        cable.confirm.assert_called_once_with(4, 0x6000)

    def test_link_requires_thirty_consistent_full_words(self):
        for lanes, word in ((1, 0x7E2F), (2, 0x7E4F), (4, 0x7E8F), (8, 0x7F0F)):
            cable = Mock()
            cable.read.return_value = word
            report = {}
            self.assertEqual(check.check_link(cable, report), f"gen3x{lanes}")
            cable.confirm.assert_called_once_with(5, word, 30)
            self.assertEqual(report["pcie"]["samples"], 30)
            cable.confirm.side_effect = FAIL("lane changed")
            with self.assertRaises(FAIL):
                check.check_link(cable, {})
        for word in (0, 0x6C2F, 0x7E0F, 0x7E6F, 0x7F0E, 0xFFFF):
            cable = Mock()
            cable.read.return_value = word
            with self.subTest(word=word), self.assertRaises(FAIL):
                check.check_link(cable, {})
            cable.confirm.assert_not_called()


class TestLoader(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.image = self.root / "hawkeye.svf"
        self.image.write_bytes(b"synthetic data")
        self.commands = []
        for key, value in (("idVendor", "09fb"), ("idProduct", "6001"), ("devnum", "2"), ("busnum", "1")):
            port = self.root / "usb/1-2"
            port.mkdir(parents=True, exist_ok=True)
            (port / key).write_text(value)
        stack.enter_context(redirect_stderr(io.StringIO()))
        stack.enter_context(redirect_stdout(io.StringIO()))
        stack.enter_context(patch.object(check, "USERCODE", "10203040"))
        stack.enter_context(patch.object(check, "DIGEST", hashlib.sha256(self.image.read_bytes()).hexdigest()))
        stack.enter_context(patch.object(check.hw, "LOADER", list(check.hw.LOADER)))
        stack.enter_context(patch.object(check.hw, "USB", self.root / "usb"))
        stack.enter_context(patch.object(Path, "home", return_value=self.root))
        stack.enter_context(patch.object(check.shutil, "which", return_value="/mock/openFPGALoader"))
        stack.enter_context(patch.object(check.os, "access", return_value=True))
        stack.enter_context(patch.object(check.time, "sleep"))
        self.loader = stack.enter_context(patch.object(subprocess, "run", side_effect=self.simulate))
        self.before = stack.enter_context(patch.object(check.host, "preflight", return_value={"status": "USB_ONLY"}))
        stack.enter_context(patch.object(check.host, "postflight",
                                         return_value={"status": "WARNING", "message": "USB only"}))

    def simulate(self, args, **kwargs):
        if args[-1] == "-V":
            return subprocess.CompletedProcess(args, 0, "openFPGALoader v0.13.1")
        if args[-1] == "--detect":
            return subprocess.CompletedProcess(args, 0, "index 0:\n idcode 0x02e240dd")
        path = Path(args[-1])
        self.commands.append(path.name)
        if path.name == "read.svf":
            script = path.read_text()
            for expected in ("02E240DD", "10203040", "48454231"):
                self.assertIn(f"TDO ({expected}) MASK (FFFFFFFF)", script)
            for op, expected, mask in re.findall(r"SDR 5 TDI \(1([1-9A-F])\);\nSIR 10 TDI \(00C\);\n"
                                           r"SDR 32 TDI \(00000000\) TDO \(([A-F0-9]+)\) MASK \(([A-F0-9]+)\)", script):
                word = GOOD[int(op, 16)]
                data = "".join(f"A{digit}" for digit in f"{word:04X}")
                if (int(expected, 16) ^ int(data, 16)) & int(mask, 16):
                    self.assertEqual(expected, "FFFFFFFF")
                    return subprocess.CompletedProcess(args, 1, FRAME.replace("A3A1A2A6", data))
            if "TDO (A7AEA2AF)" in script:
                self.assertEqual(script.count("TDO (A7AEA2AF)"), 30)
                self.assertEqual(script.count("RUNTEST IDLE 0.100 SEC"), 30)
        return subprocess.CompletedProcess(args, 0, "end of SVF file")

    def cli(self, *args):
        with patch.object(sys, "argv", [str(self.root / "check.pyz"), *args]):
            return check.main()

    def test_read_only_accepts_exact_data_mismatch(self):
        cable = check.Cable(self.root, 12, ("1-2", 2))
        self.assertEqual(cable.read(1), 0x3126)
        for rc, output in ((0, "end of SVF file"), (2, FRAME), (1, FRAME + "\nextra"),
                           (1, FRAME.replace("A3A1", "03A1")), (1, FRAME.replace("FFFFFFFF", "48454231")),
                           (1, FRAME.replace("FFFFFFFF", "10203040")), (1, "USB timeout\n" + FRAME),
                           (1, "Error reading USB\n" + FRAME), (1, FRAME + "\n" + FRAME)):
            self.loader.side_effect = None
            self.loader.return_value = subprocess.CompletedProcess([], rc, output)
            with self.subTest(output=output, rc=rc), self.assertRaises(FAIL):
                cable.read(1)

    def test_absolute_loader_path(self):
        check.hw.LOADER[0] = "/mock/openFPGALoader"
        self.assertEqual(check.Cable(self.root, 12, ("1-2", 2)).read(1), 0x3126)

    def test_readback_diagnostic_never_excuses_program_error(self):
        self.loader.return_value = subprocess.CompletedProcess([], 1, FRAME)
        self.loader.side_effect = None
        cable = check.Cable(self.root, 12, ("1-2", 2))
        with self.assertRaises(FAIL):
            cable.program(self.image.read_bytes())
        with self.assertRaises(FAIL):
            cable.confirm(5, 0x7E2F, 30)

    def test_one_load_then_status_without_image(self):
        result = self.root / "run.json"
        self.assertEqual(self.cli("--json", str(result)), 0)
        record = json.loads(result.read_text())
        self.assertEqual((record["status"], record["host"]["status"]), ("PASS", "WARNING"))
        self.assertEqual(self.commands.count("hawkeye.svf"), 1)
        self.image.unlink()
        self.assertEqual(self.cli("--status"), 0)
        self.assertEqual(self.commands.count("hawkeye.svf"), 1)

    def test_partial_status_fails_but_preserves_link_and_error_details(self):
        result = self.root / "partial.json"
        with patch.dict(GOOD, {2: 0xE5E9, 4: 0x3000}):
            self.assertEqual(self.cli("--status", "--json", str(result)), 1)
        record = json.loads(result.read_text())
        self.assertEqual(record["status"], "FAIL")
        self.assertEqual(record["banks"]["B"]["failed_address"], 0x89ABCDEF)
        self.assertEqual(record["pcie"]["samples"], 30)
        self.assertNotIn("hawkeye.svf", self.commands)

    def test_wrong_image_hold_and_cancel(self):
        self.image.write_bytes(b"not the release")
        self.assertEqual(self.cli(), 1)
        self.before.assert_not_called()
        self.image.write_bytes(b"synthetic data")
        hold = self.root / ".cache/quartus-jtag/farm-bringup.hold"
        hold.parent.mkdir(parents=True, exist_ok=True)
        hold.write_text("prior recovery")
        self.assertEqual(self.cli(), 1)
        self.assertEqual(hold.read_text(), "prior recovery")
        hold.unlink()
        self.before.side_effect = KeyboardInterrupt
        self.assertEqual(self.cli(), 130)
        self.assertEqual(self.commands, [])

    def test_loader_timeout(self):
        self.loader.side_effect = subprocess.TimeoutExpired("openFPGALoader", 20)
        self.assertEqual(self.cli(), 1)
        self.assertEqual(self.commands, [])


if __name__ == "__main__":
    unittest.main()
