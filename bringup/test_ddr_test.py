"""Offline full-run and Si5338 restoration tests. No FPGA or Quartus needed."""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import ddr_test as api, hawkeye as hw
else:
    import ddr_test as api
    import hawkeye as hw


class DDR(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.object(hw, "IMAGES", self.root))
        stack.enter_context(patch.object(Path, "home", return_value=self.root))
        stack.enter_context(patch.object(api.time, "sleep"))
        stack.enter_context(patch.object(shutil, "which", return_value="mock"))
        stack.enter_context(patch.object(hw, "cable", return_value=("1-1", 8)))
        stack.enter_context(patch.object(hw, "quartus_cable", return_value="USB-Blaster [1-1]"))
        self.detect = stack.enter_context(patch.object(hw, "check_locked"))
        self.program = stack.enter_context(patch.object(hw, "program_sof", side_effect=self.program_sof))
        self.stp = stack.enter_context(patch.object(subprocess, "run", side_effect=self.quartus))
        stack.enter_context(patch.dict(api.SOF_SHA256))
        for profile in api.SOF_SHA256:
            data = profile.encode()
            (self.root / f"{profile}.sof").write_bytes(data)
            api.SOF_SHA256[profile] = hashlib.sha256(data).hexdigest()
        self.actions = []
        self.fail = None

    def program_sof(self, path, cable, selected, fd):
        self.profile = path.read_text()
        self.lock = fd
        self.assertEqual(selected, ("1-1", 8))

    def quartus(self, argv, **options):
        self.assertEqual(options["pass_fds"], (self.lock,))
        self.assertEqual(options["env"]["HAWKEYE_JTAG_CABLE"], "USB-Blaster [1-1]")
        self.assertEqual(argv[:2], ["quartus_stp", "-t"])
        action = argv[3] if Path(argv[2]) == api.CLOCK else "measure"
        self.actions.append(action)
        if action == "apply":
            self.assertEqual(argv[4], self.profile)
            self.snapshot = Path(argv[5])
            self.snapshot.write_text("saved")
            log = f"SI5338_PROFILE_APPLIED {self.profile}"
        elif action == "restore":
            self.assertEqual(Path(argv[5]).read_text(), "saved")
            log = "SI5338_ORIGINAL_PROFILE_RESTORED"
        else:
            self.assertEqual(argv[2:], [str(api.STRESS), self.profile[3:]])
            log = (api.HERE / "captures" / f"{self.profile}.txt").read_text()
            if self.fail == "interrupt":
                raise KeyboardInterrupt
            if self.fail == "wrong":
                log = (api.HERE / "captures/ddr2400t.txt").read_text()
        if self.fail == action:
            return subprocess.CompletedProcess(argv, 1, "BANK_B_STRESS_ERROR burst_address=0x10 failed_words=0x01")
        return subprocess.CompletedProcess(argv, 0, log + "\nInfo: Quartus Prime Signal Tap was successful. 0 errors")

    def test_both_captures(self):
        for rate in ("1600", "2400t"):
            result = api.run(rate, allow_overclock=rate == "2400t")
            self.assertEqual(self.profile, "ddr" + rate)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["banks"]["A"]["verified_mib"], 4096)
            self.assertEqual(result["samples"][-1]["verified_mib"], 16384)
            self.assertTrue(result["clock_restored"])
            self.assertFalse(self.snapshot.exists())
        self.assertEqual(self.actions, ["apply", "measure", "restore"] * 2)

    def test_guards_before_jtag(self):
        for flags in ([], ["--overwrite-ddr"], ["--replace-sram"],
                      ["--overwrite-ddr", "--replace-sram", "--rate", "2400t"]):
            with patch.object(sys, "argv", ["ddr_test.py", *flags]), self.assertRaises(SystemExit):
                api.main()
        with self.assertRaises(ValueError):
            api.run("2400t")
        (self.root / "ddr1600.sof").write_bytes(b"wrong")
        with self.assertRaises(OSError):
            api.run()
        self.detect.assert_not_called()
        self.program.assert_not_called()

    def test_cleanup_on_fault(self):
        for self.fail, exception in (("apply", hw.CheckFailed), ("interrupt", KeyboardInterrupt),
                                     ("wrong", hw.CheckFailed)):
            report = {}
            with self.assertRaises(exception):
                api.run(report=report)
            self.assertTrue(report["clock_restored"])
            self.assertEqual(self.actions[-1], "restore")
            self.assertFalse(self.snapshot.exists())

    def test_failure_receipt(self):
        self.fail = "measure"
        stdout = io.StringIO()
        with patch.object(sys, "argv", ["ddr_test.py", "--replace-sram", "--overwrite-ddr", "--json"]), \
                contextlib.redirect_stdout(stdout):
            self.assertEqual(api.main(), 1)
        receipt = json.loads(stdout.getvalue())
        self.assertTrue(receipt["clock_restored"])
        self.assertIn("failed_words=0x01", receipt["problem"])

    def test_unverified_restore_retains_snapshot(self):
        self.fail = "restore"
        report = {}
        with self.assertRaisesRegex(hw.CheckFailed, "Clock restoration unconfirmed"):
            api.run(report=report)
        self.assertFalse(report["clock_restored"])
        self.assertEqual(self.snapshot.read_text(), "saved")
        self.snapshot.unlink()
        self.snapshot.parent.rmdir()


@unittest.skipUnless(shutil.which("tclsh"), "requires Tcl 8.6 for the virtual JTAG model")
class Clock(unittest.TestCase):
    def test_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "mock.tcl"
            script.write_text(TCL)
            for profile in ("ddr1600", "ddr2400t", "sfp"):
                result = subprocess.run(["tclsh", script, api.CLOCK, Path(tmp) / profile, profile],
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"RESTORE_PASS {profile}", result.stdout)


# Simulate only Quartus primitives. Exercise the real bridge, divider,
# readback, clock setup and restore procedures against volatile registers.
TCL = r"""
package provide ::quartus::jtag 1.0
proc get_hardware_names {} {return Mock}
proc get_device_names {args} {return 10AX048}
foreach name {open_device close_device device_lock device_unlock after} {
    proc $name args {}
}
unset -nocomplain ::env(HAWKEYE_JTAG_CABLE)
proc device_virtual_ir_shift {a i b insn args} {set ::instruction $insn}
proc device_virtual_dr_shift {a i b len args} {
    global instruction regs reply expected profile snapshot
    if {$i in {7 8}} {
        if {$instruction == 0} {return [expr {$i == 7 ? "48454D41" : "48454D42"}]}
        if {$instruction == 6} {return 53545253}
        if {$instruction == 2} {return [format %08x $expected]}
    }
    if {$profile eq "sfp" && !$i} {
        if {$len == 32} {return 48455334}
        return [format %020llX [expr {61035 << 32}]]
    }
    if {$i != ($profile eq "sfp" ? 5 : 0)} {error "Wrong clock index"}
    if {$instruction == 1} {return 48454350}
    if {$instruction == 2} {return [format %08x $reply]}
    scan [lindex $args end] %x data
    set address [expr {$data & 255}]
    if {$data & 0x1000000} {
        if {![file exists $snapshot]} {error "write before snapshot"}
        set regs($address) [expr {($data >> 16) & 255}]
    }
    set reply [expr {(~$reply & 0x10000) | $regs($address)}]
    return 0
}
set reply 0
for {set i 0} {$i < 256} {incr i} {set regs($i) [expr {($i * 7) & 255}]}
array set regs {2 38 3 8 36 0 38 0 218 8 246 2 255 0}
array set original [array get regs]
lassign $argv script snapshot profile
set expected [expr {$profile eq "ddr2400t" ? 117188 : 78125}]
set argv [list apply $profile $snapshot]
source $script
if {$regs(87) != ($profile eq "ddr2400t" ? 2 : 4)} {error "bad clock divider"}
set argv [list restore $profile $snapshot]
source $script
foreach i [array names original] {
    if {$regs($i) != $original($i)} {error "changed R$i"}
}
puts "RESTORE_PASS $profile"
"""


if __name__ == "__main__":
    unittest.main()
