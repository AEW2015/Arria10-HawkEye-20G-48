"""Offline checks of Quartus readback and fresh clock completions."""

import shutil
import subprocess
import unittest
from unittest.mock import patch

if __package__:
    from . import quartus_probe as probe
else:
    import quartus_probe as probe


class TestQuartusProbe(unittest.TestCase):
    def test_native_width_and_stability(self):
        header = "HAWKEYE_ID 15407939 48455043\n"
        rows = [f"HAWKEYE_LINK {index} 00007E2F" for index in range(30)]
        with patch.object(probe.ddr_test, "quartus_stp") as run:
            run.return_value = header + "\n".join(rows)
            self.assertEqual(probe.read("native", "mock", 7, "gen3")["status_word"], "0x00007E2F")
            with self.assertRaises(probe.hw.CheckFailed):
                probe.read("native", "mock", 7)
            for bad in (rows[:-1], rows + rows, [*rows[:29], "HAWKEYE_LINK 29 00007F0F"]):
                run.return_value = header + "\n".join(bad)
                with self.assertRaises(probe.hw.CheckFailed):
                    probe.read("native", "mock", 7, "gen3")

    def test_clock_receipt(self):
        good = "HAWKEYE_ID 153B8566 48454350\nHAWKEYE_REG2 0 A6\nHAWKEYE_REG2 1 26"
        with patch.object(probe.ddr_test, "quartus_stp", return_value=good) as run:
            self.assertEqual(probe.read("clock", "mock", 7)["reads"], 2)
            for bad in ("153B8566", "48454350", "A6", "1 26"):
                run.return_value = good.replace(bad, "00")
                with self.assertRaises(probe.hw.CheckFailed):
                    probe.read("clock", "mock", 7)

    @unittest.skipUnless(shutil.which("tclsh"), "Tcl required for Virtual JTAG simulation")
    def test_tcl_reads_and_timeout(self):
        def simulate(script, args, selected, fd):
            model = r"""
package provide ::quartus::jtag 1.0
proc get_hardware_names {} {return {mock}}
proc get_device_names args {return {10AX048}}
foreach method {device_lock device_unlock open_device close_device after} {proc $method args {}}
proc device_ir_shift args {if {[lindex $args 1] != 7} {error "Expected USERCODE"}}
proc device_dr_shift args {return [format %08X $::expected_user]}
proc device_virtual_ir_shift args {set ::ir [lindex $args 3]}
set toggle 0
proc device_virtual_dr_shift args {
    if {$::profile eq "native"} {
        return [format %08X [expr {$::ir ? 0x00007F0F : 0x48455043}]]
    }
    if {$::ir == 1} {return 48454350}
    if {$::ir == 3} {
        if {[lindex $args end] ne "00007102"} {error "Unexpected I2C request"}
        if {!$::stuck} {set ::toggle [expr {1 - $::toggle}]}
    }
    return [format %08X [expr {($::toggle << 16) | 0x26}]]
}
"""
            model += f"set argv {{{' '.join(args)}}}\nset stuck {int(stuck)}\n"
            model += "if {[catch {source {" + str(script) + "}} msg]} {puts stderr $msg; exit 1}\n"
            result = subprocess.run(["tclsh"], input=model, capture_output=True, text=True, timeout=5)
            if result.returncode:
                raise probe.hw.CheckFailed(result.stderr)
            return result.stdout

        with patch.object(probe.ddr_test, "quartus_stp", side_effect=simulate):
            stuck = False
            self.assertEqual(probe.read("native", "mock", 7)["samples"], 30)
            self.assertEqual(probe.read("clock", "mock", 7)["reg2_low6"], "0x26")
            stuck = True
            with self.assertRaisesRegex(probe.hw.CheckFailed, "did not complete"):
                probe.read("clock", "mock", 7)
