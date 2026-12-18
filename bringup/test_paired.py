"""Offline tests of both programming paths, streamed readings and clock recovery."""
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import paired as api, quartus_probe
    from .test_interfaces import link_log
else:
    import paired as api
    import quartus_probe
    from test_interfaces import link_log


CABLE, FD = ("1-2", 3), 7
ROUTES = (("quartus", "sof"), ("openFPGALoader", "svf"))
CAPTURES = Path(__file__).parent / "captures"


class Paired(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.images = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(api.hw, "IMAGES", self.images))
        for name in ("CONFIG", "TARGET", "event"):
            stack.enter_context(patch.object(api, name, getattr(api, name)))
        stack.enter_context(patch.object(api.programmers, "apply"))
        stack.enter_context(patch.object(api.time, "sleep"))
        self.cable = stack.enter_context(patch.object(api.hw, "cable", return_value=CABLE))
        self.chain = stack.enter_context(patch.object(api.hw, "quartus_cable", return_value="test cable"))
        self.program = stack.enter_context(patch.object(api.hw, "program_sof", side_effect=self.sof))
        self.play = stack.enter_context(patch.object(api.hw, "play", side_effect=self.svf))
        self.probe = stack.enter_context(patch.object(api.hw, "check_locked", side_effect=self.check))
        self.quartus = stack.enter_context(patch.object(quartus_probe, "read"))
        self.stp = stack.enter_context(patch.object(api.ddr_test, "quartus_stp", side_effect=self.signal_tap))
        self.events, self.steps = [], []
        self.capture = None

    def select(self, tool, link="gen3x8"):
        name = api.programmers.LOADERS[tool]
        api.configure({"preferred": tool, "paths": {name: "/mock/" + name}},
                      lambda phase, detail, **fields: self.events.append((phase, fields)), link)

    def fixtures(self):
        # Hash small, distinct test payloads. Exercise image() itself on every load.
        digests = {}
        for name in api.DIGESTS:
            data = name.encode("ascii")
            (self.images / name).write_bytes(data)
            digests[name] = sha256(data).hexdigest()
        changes = patch.dict(api.DIGESTS, digests)
        changes.start()
        self.addCleanup(changes.stop)

    def sof(self, path, name, cable, fd):
        self.assertEqual((name, cable, fd), ("test cable", CABLE, FD))
        self.assertEqual(path.read_bytes(), path.name.encode("ascii"))
        self.steps.append(path.name)

    def svf(self, path, cable, timeout, pass_fds):
        self.assertEqual((cable, timeout, pass_fds), (CABLE, 1200, (FD,)))
        self.assertEqual(path.read_bytes(), path.name.encode("ascii"))
        self.steps.append(path.name)

    def check(self, profile, data, row, fd):
        self.assertIsNone(data)
        self.assertEqual(fd, FD)
        if profile:
            self.assertEqual(row["link_target"], api.TARGET)
            row["measurements"] = {"reads": 2} if profile == "clock" else {"samples": 30}

    def signal_tap(self, script, args, cable, fd, **options):
        self.assertEqual((cable, fd), (CABLE, FD))
        if script == api.ddr_test.CLOCK:
            action, profile, path = args
            self.steps.append(action)
            if action == "apply":
                self.profile = profile
                Path(path).write_text("saved")
                return "SI5338_PROFILE_APPLIED " + profile
            self.assertEqual((action, profile, Path(path).read_text()), ("restore", self.profile, "saved"))
            return "SI5338_ORIGINAL_PROFILE_RESTORED"
        if self.profile == "sfp":
            self.assertEqual((script, args), (api.ddr_test.SFP, []))
        else:
            self.assertEqual((script, args), (api.ddr_test.STRESS, [self.profile[3:]]))
        self.steps.append("read")
        text = (CAPTURES / ((self.capture or self.profile) + ".txt")).read_text()
        for line in text.splitlines(keepends=True):
            options["on_line"](line)
        return text

    def test_legacy_hashes_and_pair_coverage(self):
        expected = {f"{design}.{fmt}" for design in api.programmers.DESIGNS for _, fmt in ROUTES}
        self.assertEqual(set(api.DIGESTS), expected)
        self.assertEqual(len(set(api.DIGESTS.values())), 16)
        for module in (api.hw, api.ddr_test, api.interfaces):
            for name, digest in module.SOF_SHA256.items():
                self.assertEqual(api.DIGESTS[name + ".sof"], digest)
        for name, digest in api.hw.SHA256.items():
            self.assertEqual(api.DIGESTS[name + ".svf"], digest)

    def test_rehash_at_load_before_cable_access(self):
        self.fixtures()
        self.assertTrue(all(row["status"] == "PASS" for row in api.inventory().values()))
        for tool, fmt in ROUTES:
            self.select(tool)
            name = "native." + fmt
            (self.images / name).write_bytes(b"changed")
            self.assertEqual(api.inventory()[name]["status"], "ERROR")
            with self.assertRaisesRegex(OSError, "SHA-256"):
                api.load(name, FD)
        self.assertRaises(ValueError, api.image, "../native.sof")
        self.cable.assert_not_called()
        self.assertEqual(self.steps, [])

    def test_no_implicit_format_switch(self):
        api.CONFIG = None
        self.assertRaises(RuntimeError, api.selected_file, "clock")
        for tool, fmt in ROUTES:
            self.select(tool)
            for design in api.programmers.DESIGNS:
                other = design + (".sof" if fmt == "svf" else ".svf")
                self.assertRaises(ValueError, api.load, other, FD)
        self.cable.assert_not_called()

    def test_clock_and_native_use_selected_programmer_and_probe(self):
        self.fixtures()
        for tool, fmt in ROUTES:
            self.select(tool, "gen3x4")
            self.quartus.side_effect = [{"reads": 2}, {"samples": 30}]
            row = {}
            api.peripheral(f"clock.{fmt}", FD, row)
            self.assertEqual(row["measurements"], {"reads": 2})
            name = f"native.{fmt}"
            native = api.program_pcie(name, FD)
            self.assertEqual(native["measurements"], {"samples": 30})
            self.assertEqual(native["sha256"], api.DIGESTS[name])
            self.assertEqual(self.steps[-2:], [f"clock.{fmt}", name])
            if tool == "quartus":
                self.quartus.assert_called_with("native", CABLE, FD, link="gen3x4")
                self.play.assert_not_called()
                self.probe.assert_not_called()
        self.assertEqual((self.program.call_count, self.play.call_count), (2, 2))
        self.assertEqual(self.quartus.call_count, 2)
        self.assertEqual([c.args[0] for c in self.probe.call_args_list], [None, "clock", None, "native"])

    def test_pcie_designs_verify_the_selected_link(self):
        self.fixtures()
        self.stp.side_effect = None
        for tool, fmt in ROUTES:
            self.select(tool, "gen3x2")
            for design in ("pcie-dma", "pcie-pio", "pcie-native"):
                name = f"{design}.{fmt}"
                self.stp.return_value = link_log(design == "pcie-native", width=2)
                result = api.program_pcie(name, FD)
                self.assertEqual(result["measurements"]["width"], 2)
                self.assertEqual(result["sha256"], api.DIGESTS[name])
                self.stp.assert_called_with(api.ddr_test.PROJECTS / "pcie_probe/read_link.tcl",
                                            ["native"] if design == "pcie-native" else [], CABLE, FD)
        self.stp.return_value = link_log(width=4)
        self.assertRaises(ValueError, api.program_pcie, "pcie-dma.svf", FD)
        self.assertRaises(ValueError, api.program_pcie, "ddr1600.svf", FD)
        self.assertRaises(ValueError, api.peripheral, "pcie-pio.svf", FD, {})

    def test_ddr_profiles_stream_samples_and_restore(self):
        self.fixtures()
        for tool, fmt in ROUTES:
            self.select(tool)
            for rate in ("1600", "2400t"):
                name = f"ddr{rate}.{fmt}"
                row = {}
                self.events.clear()
                api.peripheral(name, FD, row)
                self.assertEqual(self.steps[-4:], [name, "apply", "read", "restore"])
                self.assertTrue(row["clock_restored"])
                self.assertEqual((row["status"], row["rate"]), ("PASS", rate))
                progress = [e["banks"] for _, e in self.events if "banks" in e]
                self.assertEqual(len(progress), len(row["samples"]))
                self.assertNotIn("B", progress[0])
                self.assertEqual(progress[-1], {"A": 4096, "B": 16384})
                for sample in row["samples"][-2:]:
                    self.assertEqual(sample["status"], 0xE5)
                    self.assertEqual(sample["reference_hz"], row["banks"][sample["bank"]]["reference_hz"])

    def test_ddr_rate_mismatch_rejected_after_restore(self):
        self.fixtures()
        self.select("quartus")
        self.capture = "ddr2400t"
        row = {}
        with self.assertRaisesRegex(api.hw.CheckFailed, "profile"):
            api.peripheral("ddr1600.sof", FD, row)
        self.assertTrue(row["clock_restored"])
        self.assertNotIn("banks", row)

    def test_sfp_reloads_same_image_after_clock_setup(self):
        self.fixtures()
        for tool, fmt in ROUTES:
            self.select(tool)
            name = f"sfp.{fmt}"
            self.events.clear()
            row = {}
            api.peripheral(name, FD, row)
            self.assertEqual(self.steps[-5:], [name, "apply", name, "read", "restore"])
            self.assertTrue(row["clock_restored"])
            self.assertEqual(row["measurements"]["good"], 50)
            self.assertEqual([e["calibration"] for step, e in self.events if step == "load"], [False, True])
            self.assertEqual([e["samples"] for _, e in self.events if "samples" in e], list(range(1, 51)))

    def test_sfp_calibration_failure_still_restores_clocks(self):
        self.fixtures()
        self.select("openFPGALoader")
        self.play.side_effect = [None, api.hw.CheckFailed("calibration interrupted")]
        row = {}
        with self.assertRaisesRegex(api.hw.CheckFailed, "calibration interrupted"):
            api.peripheral("sfp.svf", FD, row)
        self.assertEqual(self.steps, ["apply", "restore"])
        self.assertTrue(row["clock_restored"])
        self.assertNotIn("measurements", row)


if __name__ == "__main__":
    unittest.main()
