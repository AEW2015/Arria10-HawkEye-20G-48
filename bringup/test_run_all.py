"""Simulate the notebook sequence and both transports without touching a board."""
from contextlib import ExitStack, nullcontext, redirect_stdout
from io import StringIO
import json
import shlex
import subprocess
import unittest
from unittest.mock import patch

if __package__:
    from . import run_all as api
else:
    import run_all as api


BDF, ROOT = "0000:02:00.0", "0000:00:01.1"


class TestSequence(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(redirect_stdout(StringIO()))
        stack.enter_context(patch.object(subprocess, "run", side_effect=AssertionError("No subprocesses")))
        self.which = stack.enter_context(patch.object(api.shutil, "which", return_value="/mock"))
        for module in (api.hawkeye, api.ddr_test, api.interfaces):
            stack.enter_context(patch.object(module, "image", return_value=b"mock"))
        self.device = stack.enter_context(patch.object(api, "device", side_effect=self.load))
        self.host = stack.enter_context(patch.object(api, "host_check", side_effect=self.check))
        self.before = dict(status="PASS", bdf=BDF, upstream=ROOT, problems=[], command="0x0002",
                           driver=None, live_id="1172:a149", pci_id="1172:a149")
        self.faults = {}
        self.transfers = {}
        self.digests = {}

    def load(self, name, link):
        if name == "jtag":
            return {"status": "PASS"}
        result = {"status": "PASS", name.split(".")[1] + "_sha256": self.digests[name]}
        if name.startswith(("ddr", "sfp")):
            result["clock_restored"] = True
        result.update(self.faults.get(name, {}))
        return result

    def check(self, host, bdf, upstream, link, profile=None, transfer=False):
        if not profile:
            return self.before
        self.assertEqual((bdf, upstream, transfer), (BDF, ROOT, True))
        result = dict(status="PASS", transfer="PASS", reason="mock", evidence={"state_restored": True},
                      pcie={"driver": None, "command": "0x0002"})
        result.update(self.transfers.get(profile, {}))
        return result

    def start(self, **options):
        record = api.start(**options)
        self.digests = {name: row.get("sha256") for name, row in record["inventory"].items()}
        return record

    def test_full_run(self):
        record = self.start(overclock=True, loopbacks=True, link="gen3x2")
        snapshots = []
        api.exercise(record, confirm="5B23", checkpoint=lambda row: snapshots.append(json.dumps(row)))
        self.assertEqual(tuple(record["images"]), api.ORDER)
        self.assertEqual(len(record["images"]), 10)
        self.assertEqual(list(record["hosts"]), [n for n in api.ORDER if n.split(".")[0] in api.PCI])
        self.assertEqual(json.loads(snapshots[-1])["recovery"], "PASS")
        self.assertTrue(all(call.args[1] == "gen3x2" for call in self.device.call_args_list))
        with self.assertRaises(RuntimeError):
            api.exercise(record, confirm="5B23")

    def test_offline_and_cancel(self):
        record = self.start(offline=True)
        api.exercise(record, confirm="5B23")
        self.device.assert_not_called()
        self.host.assert_not_called()
        record = self.start()
        with patch("builtins.input", return_value="no") as prompt:
            api.exercise(record)
        prompt.assert_called_once()
        self.device.assert_called_once_with("jtag", "gen3")
        self.assertFalse(record["images"])

    def test_skipped_and_limited_tools(self):
        planned = self.start()["cases"]
        self.assertEqual({name for name, reason in planned.items() if reason}, {"ddr2400t.sof", "sfp.sof"})
        self.which.side_effect = lambda name: name == "openFPGALoader"
        record = self.start()
        api.exercise(record, confirm="5B23")
        self.assertEqual(list(record["images"]), ["clock.svf", "native.svf"])
        self.assertEqual(record["recovery"], "PASS")
        self.which.side_effect = lambda name: False
        self.assertTrue(api.ready(self.start()))

    def test_incomplete_kit_including_skipped_image(self):
        def read_image(profile):
            if profile == "sfp":
                raise OSError("missing image")
            return b"mock"

        api.interfaces.image.side_effect = read_image
        record = self.start()
        self.assertEqual(record["inventory"]["sfp.sof"]["status"], "ERROR")
        api.exercise(record, confirm="5B23")
        self.device.assert_called_once_with("jtag", "gen3")

    def test_busy_or_unidentified_slot(self):
        for changes in (dict(driver="vfio-pci"), dict(command="0x0004"), dict(live_id="1172:a148"),
                        dict(problems=["Expected upstream 0000:00:03.0"])):
            with self.subTest(changes=changes):
                record = self.start()
                record["before"] = dict(self.before, **changes)
                self.assertTrue(api.ready(record))

    def test_no_host_function_blocks_transfers(self):
        self.before = dict(status="FAIL", problems=["No matching PCI function"])
        record = self.start()
        api.exercise(record, confirm="5B23")
        self.assertEqual(record["hosts"]["native.sof"]["transfer"], "BLOCKED")
        self.host.assert_called_once()
        self.assertTrue(api.ready(self.start(host="bench")))

    def test_digest_mismatch_stops_and_restores(self):
        self.faults["pcie-pio.sof"] = {"sof_sha256": "wrong"}
        record = self.start()
        api.exercise(record, confirm="5B23")
        self.assertEqual(record["images"]["pcie-pio.sof"]["status"], "FAIL")
        self.assertEqual(list(record["hosts"]), ["native.sof"])
        self.assertEqual(record["recovery"], "PASS")

    def test_ordinary_load_exception_still_restores(self):
        record = self.start()
        self.device.side_effect = [RuntimeError("lost reply"), self.load("native.sof", "gen3")]
        with self.assertRaisesRegex(RuntimeError, "lost reply"):
            api.exercise(record, confirm="5B23")
        self.assertEqual(record["recovery"], "PASS")
        self.assertIn("native.sof", record["images"])

    def test_lost_recovery_reply(self):
        record = self.start()
        self.device.side_effect = [{"status": "FAIL"}, RuntimeError("lost restore")]
        checkpoints = []
        with self.assertRaisesRegex(RuntimeError, "lost restore"):
            api.exercise(record, confirm="5B23", checkpoint=lambda row: checkpoints.append(json.dumps(row)))
        last = json.loads(checkpoints[-1])
        self.assertIn("ended", last)
        self.assertEqual(last["recovery"], "ERROR")

    def test_clock_hold(self):
        self.faults["ddr1600.sof"] = dict(status="FAIL", clock_restored=False)
        record = self.start()
        with self.assertRaises(RuntimeError):
            api.exercise(record, confirm="5B23")
        self.assertEqual(record["recovery"], "HOLD")
        self.assertEqual(list(record["images"])[-1], "ddr1600.sof")

    def test_host_hold(self):
        for issue in (dict(status="FAIL", transfer="FAIL", evidence={}),
                      dict(status="BLOCKED", transfer="BLOCKED", pcie={"driver": "vfio-pci"}),
                      dict(pcie={"command": "0x0004"})):
            with self.subTest(issue=issue):
                self.transfers["pcie-pio"] = issue
                record = self.start()
                with self.assertRaises(RuntimeError):
                    api.exercise(record, confirm="5B23")
                self.assertEqual(record["recovery"], "HOLD")
                self.assertEqual(list(record["images"])[-1], "pcie-pio.sof")


class TestTransport(unittest.TestCase):
    @patch.object(api, "json_call")
    def test_programming_options(self, invoke):
        for image in ("jtag", *api.ORDER):
            api.device(image, "gen3x4")
            args = invoke.call_args.args[0]
            self.assertIn("--json", args)
            self.assertEqual("--replace-sram" in args, image != "jtag")
            self.assertEqual("--overwrite-ddr" in args, image.startswith("ddr"))
            self.assertEqual("--allow-overclock" in args, image == "ddr2400t.sof")
            if image.split(".")[0] in api.PCI:
                self.assertEqual(args[args.index("--link") + 1], "gen3x4")

    @patch.object(subprocess, "run")
    def test_json_receipts(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b'{"status":"PASS","boot_id":"private"}')
        self.assertEqual(api.json_call(["mock"]), {"status": "PASS"})
        for code, data in ((0, b"broken"), (0, b"[]"), (0, b'{"status":"FAIL"}'),
                           (1, b'{"status":"PASS"}'), (255, b'{"status":"ERROR"}')):
            run.return_value = subprocess.CompletedProcess([], code, data)
            with self.assertRaises(RuntimeError):
                api.json_call(["mock"])

    @patch.object(api.hawkeye, "reserve", return_value=nullcontext())
    @patch.object(api, "json_call")
    def test_remote(self, invoke, reserve):
        for host, bdf in (("-oBad", BDF), ("bench", "invalid"), ("bench", None)):
            with self.assertRaises(ValueError):
                api.host_check(host, bdf, ROOT, "gen3", "pcie-pio", True)
        reserve.assert_not_called()
        invoke.side_effect = [dict(transfer="BLOCKED", reason="Access denied"),
                              dict(status="PASS", transfer="PASS")]
        self.assertEqual(api.host_check("bench", BDF, ROOT, "gen3", "pcie-pio", True)["transfer"], "PASS")
        stage, retry = invoke.call_args_list
        self.assertEqual(stage.args[0][0], "ssh")
        self.assertEqual(set(json.loads(stage.kwargs["data"])),
                         {"pcie.py", "pio.py", "host_test.py", "scatter_log.py",
                          "dma_smoke.c", "vendor_bandwidth.h"})
        args = shlex.split(stage.args[0][-1])
        self.assertIn("--transfer", args)
        self.assertNotIn("sudo", args)
        self.assertFalse(retry.kwargs)
        self.assertEqual(shlex.split(retry.args[0][-1])[:3], ["sudo", "-n", "/usr/bin/hawkeye-host-test"])


if __name__ == "__main__":
    unittest.main()
