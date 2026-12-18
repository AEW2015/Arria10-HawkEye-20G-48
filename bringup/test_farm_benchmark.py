"""Offline tests for the optional, attended Farm qualification."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

if __package__:
    from . import farm_benchmark as client
else:
    import farm_benchmark as client

with patch.object(sys, "path", [str(client.KIT), *sys.path]):
    from farm_dma import farm_session as admin


class FarmTest(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(subprocess, "run", side_effect=AssertionError("unexpected device call")))
        self.stack = stack
        self.temp = Path(stack.enter_context(tempfile.TemporaryDirectory()))

    def test_session_stages_agree(self):
        self.assertEqual(client.ORDER, admin.ORDER)
        self.assertEqual((client.BDF, client.PORT), (admin.BDF, admin.PORT))
        self.assertEqual(set(client.DRIVERS.values()), {admin.NATIVE, admin.VENDOR, admin.WINDOWS})
        self.assertIn("vendor_bandwidth.h", client.build_inputs()[admin.VENDOR])
        with self.assertRaises(RuntimeError):
            client.Farm("local")
        self.assertEqual(client.benchmark("farm", confirm="no"), {"status": "CANCELLED"})

    def test_operator_approval_binds_bundle(self):
        modules = io.BytesIO()
        with zipfile.ZipFile(modules, "w") as z:
            z.writestr("platform.json", '{"boot":"dummy", "kernel":"test"}')
            for name in client.DRIVERS.values():
                z.writestr(name + ".ko", b"\x7fELFtest")
        f = client.Farm("farm")
        with patch.object(f, "call", side_effect=[modules.getvalue(), b"/var/tmp/hawkeye-12345678", b""]) as call:
            record = f.stage()
        self.assertEqual(record["kernel"], "test")
        bundle = call.call_args.kwargs["data"]
        self.assertIn(hashlib.sha256(bundle).hexdigest(), f.command)
        with zipfile.ZipFile(io.BytesIO(bundle)) as z:
            settings = json.loads(z.read("session.json"))
            self.assertNotIn("boot", record)
            for key, token in f.tokens.items():
                self.assertEqual(settings["tokens"][key], client.digest(token))
                self.assertNotIn(token.decode(), f.command)
        self.assertNotIn("sudo", f.command)
        self.assertIn("start.py", f.command)
        self.assertLess(len(f.command), 140)
        compile(client.LAUNCH, "start.py", "exec")
        compile(client.BOOTSTRAP, "bootstrap", "exec")
        compile(client.BUILD, "build", "exec")

    def test_short_command_checks_digest_before_sudo(self):
        launch = self.temp / "start.py"
        payload = self.temp / "session.pyz"
        payload.write_bytes(b"offline test")
        digest = hashlib.sha256(payload.read_bytes()).hexdigest()
        code = compile(client.LAUNCH, "start.py", "exec")
        with patch.object(sys, "argv", [str(launch), digest]), patch.object(sys.stdin, "isatty", return_value=True), \
                patch.object(client.os, "geteuid", return_value=1000), patch.object(subprocess, "call", return_value=0) as sudo, \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as exit_ok:
                exec(code, {"__file__": str(launch)})
            self.assertEqual(exit_ok.exception.code, 0)
            sudo.assert_called_once_with(["/usr/bin/sudo", "--", "/usr/bin/python3", "-IB", "-c",
                                          client.BOOTSTRAP, str(payload), digest])
            payload.write_bytes(b"changed")
            with self.assertRaisesRegex(SystemExit, "session changed"):
                exec(code, {"__file__": str(launch)})
            self.assertEqual(sudo.call_count, 1)

    def test_progress_separates_speed_from_integrity(self):
        data = dict(elapsed_ns=[18000000] * 3, bytes_per_trial=96 * 1024**2, rate_gate="FAIL")
        row = dict(status="PASS", pcie=dict(link_actual="gen3x8"), evidence=data)
        text = client.progress("native.sof", row)
        self.assertIn("data PASS", text)
        self.assertIn("80% speed target FAIL", text)

    def test_wrong_stage_rejected(self):
        (self.temp / "stage").write_bytes(b"other")
        with self.assertRaisesRegex(RuntimeError, "Unexpected stage"):
            admin.wait_signal({"stage": str(self.temp), "tokens": {"stage": "invalid"}}, "stage", 1)

    def test_incomplete_driver_does_not_release_buffers(self):
        path = self.temp / "module" / admin.VENDOR / "parameters"
        path.mkdir(parents=True)
        (path / "result").write_text('{"status":"HOLD"}')
        with patch.object(admin, "Path", return_value=self.temp / "module"), patch.object(subprocess, "run") as call:
            with self.assertRaisesRegex(RuntimeError, "not retired"):
                admin.driver(admin.VENDOR, False, self.temp)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[0][0], "/usr/sbin/insmod")

    def test_unassigned_window_cannot_start_driver(self):
        same = dict(status="FAIL", bars={}, live_id="1172:e001", driver=None,
                    command="0x0", utc="sample", link_actual="gen3x8", aer=None, problems=["BAR0"])
        with patch.object(admin, "inspect", return_value=same), patch.object(admin, "assign_class_zero", return_value=None), \
                patch.object(admin, "driver") as driver:
            self.assertEqual(admin.measure("pcie-dma.sof", self.temp)["status"], "BLOCKED")
            driver.assert_not_called()

    def test_missing_bars_require_exact_class_and_layout(self):
        (self.temp / "class").write_text("0x000000")
        bars = {f"BAR{i}": dict(live_address="0x0", start="0x0", bytes=size)
                for i, size in admin.pcie.PROFILES["dma"][1].items()}
        state = dict(bars=bars, command="0x0", status="FAIL")
        with patch.object(admin, "EP", self.temp), patch.object(admin.pcie, "bridge_windows", return_value=[]):
            for word in ("start", "live_address", "bytes"):
                with patch.dict(bars["BAR0"], {word: "unexpected"}):
                    self.assertIsNone(admin.assign_class_zero("dma", state, self.temp))
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as cmd:
                result = admin.assign_class_zero("dma", state, self.temp)
                self.assertEqual(result["method"], "pci_assign_resource")
                self.assertEqual(cmd.call_count, 2)
            (self.temp / "class").write_text("0xff0000")
            self.assertIsNone(admin.assign_class_zero("dma", state, self.temp))
            self.assertIsNone(admin.assign_class_zero("native", state, self.temp))

    def test_native_setup_rejects_enabled_decoding(self):
        state = dict(command="0x2", bars={"BAR0": {"bus_address": "0x1000"}})
        with patch.object(admin, "inspect", return_value=state), self.assertRaisesRegex(RuntimeError, "BAR"):
            admin.native_bar(state, 4096)


if __name__ == "__main__":
    unittest.main()
