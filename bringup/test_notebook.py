"""Exercise the notebook offline and check provenance in the published copy."""
from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
BOOK = json.loads((ROOT / "HawkEye.ipynb").read_text(encoding="utf-8"))
CELLS = {c["id"]: c for c in BOOK["cells"] if c["cell_type"] == "code"}


class Notebook(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(os.environ, {"HAWKEYE_OFFLINE": "1", "HAWKEYE_2400T": "0",
                                                   "HAWKEYE_SFP": "0", "HAWKEYE_LOG": ""}))
        stack.enter_context(patch.dict("sys.modules", {"matplotlib": None, "IPython.display": None}))
        stack.enter_context(patch.object(sys, "path", sys.path.copy()))
        stack.enter_context(patch.object(Path, "cwd", return_value=ROOT))
        stack.enter_context(patch("builtins.input", side_effect=AssertionError("unexpected prompt")))
        stack.enter_context(patch.object(subprocess, "run", side_effect=AssertionError("unexpected device call")))
        self.env = {}

    def cell(self, key, replacement=None):
        text = "".join(CELLS[key]["source"])
        if replacement:
            text = text.replace(*replacement)
        with redirect_stdout(StringIO()) as out:
            exec(compile(text, key, "exec"), self.env)
        return out.getvalue()

    def test_offline_run_all(self):
        for key in CELLS:
            self.cell(key)
        self.assertEqual(self.env["images"], {})
        self.assertEqual(self.env["hosts"], {})
        self.assertFalse(self.env["overclock"])
        self.assertFalse(self.env["loopbacks"])
        self.assertEqual(self.env["failed_offsets"]("B", 17, 2), [1092])
        self.assertEqual(self.env["payload"], 96 * 1024**2)
        self.assertAlmostEqual(self.env["ceiling"], 7.876923, places=6)
        self.assertEqual(list(CELLS)[-1], "sfp-results")

    def test_json_export_will_not_replace_an_existing_file(self):
        for key in ("settings", "run-jtag", "load-designs"):
            self.cell(key)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "receipt.json"
            change = ("save_as = None", f"save_as = {str(path)!r}")
            self.cell("save-results", change)
            self.assertEqual(json.loads(path.read_text()), self.env["run"])
            with self.assertRaises(FileExistsError):
                self.cell("save-results", change)

    def test_published_receipt(self):
        self.cell("settings")
        api = self.env["bench"]
        record = CELLS["save-results"]["outputs"][0]["metadata"]["hawkeye"]
        self.assertFalse(record["offline"])
        self.assertEqual(record["version"], api.hawkeye.VERSION)
        self.assertEqual(record["jtag"]["measurements"]["idcode"], "0x02E240DD")
        self.assertEqual(record["recovery"], "PASS")
        self.assertEqual(set(record["images"]), set(api.ORDER))
        self.assertNotIn("boot_id", json.dumps(record))
        for name, row in record["images"].items():
            profile, fmt = name.split(".")
            hashes = (api.hawkeye.SHA256 if fmt == "svf" else
                      {**api.hawkeye.SOF_SHA256, **api.ddr_test.SOF_SHA256, **api.interfaces.SOF_SHA256})
            self.assertEqual(record["inventory"][name]["sha256"], hashes[profile])
            self.assertEqual(row[fmt + "_sha256"], hashes[profile])
            self.assertTrue(record["started"][:19] <= row["utc"][:19] <= record["ended"][:19])
            if profile in api.PCI and row["status"] == "PASS":
                host = record["hosts"][name]
                if host["transfer"] == "PASS":
                    self.assertTrue(host["evidence"])
                if host["pcie"]["status"] != "PASS":
                    self.assertEqual(host["transfer"], "BLOCKED")
        for index, cell in enumerate(CELLS.values(), 1):
            self.assertEqual(index, cell["execution_count"])
            self.assertTrue(cell["outputs"])
            for output in cell["outputs"]:
                self.assertNotEqual(output["output_type"], "error")

    def test_published_driver_measurements(self):
        self.cell("settings")
        import farm_benchmark
        record = CELLS["save-results"]["outputs"][0]["metadata"]["hawkeye"]
        current = record["farm_dma"]
        self.assertTrue(current["restored"])
        self.assertEqual(set(current["images"]), set(farm_benchmark.ORDER))
        self.assertEqual(current["build"]["source_sha256"],
                         farm_benchmark.digest(json.dumps(farm_benchmark.build_inputs(), sort_keys=True).encode()))
        self.assertEqual({mod + ".ko" for mod in farm_benchmark.DRIVERS.values()}, set(current["build"]["modules"]))
        self.assertNotIn("/var/tmp/hawkeye-", json.dumps(BOOK))
        output = "".join("".join(o.get("text", [])) for o in CELLS["trial-rates"]["outputs"])
        below = False
        for name, row in current["images"].items():
            with self.subTest(image=name):
                self.assertEqual(row["device"]["sha256"], record["inventory"][name]["sha256"])
                self.assertEqual(row["device"]["measurements"]["samples"], 30)
                self.assertTrue(row["idle"])
                self.assertEqual(row["pcie"]["link_actual"], "gen3x8")
                self.assertEqual(row["status"], row["evidence"]["status"])
                self.assertIn(row["device"]["sha256"], output)
                if row["status"] != "PASS":
                    continue
                self.assertEqual(row["pcie"]["status"], "PASS")
                for bar in row["pcie"]["bars"].values():
                    self.assertEqual(bar["status"], "PASS")
                    self.assertEqual(bar["bus_address"], bar["live_address"])
                data = row["evidence"]
                if name.startswith("native."):
                    size = 96 * 1024**2
                    self.assertEqual(data["bytes_per_trial"], size)
                    self.assertEqual(len(data["elapsed_ns"]), 3)
                    met = True
                    for ns in data["elapsed_ns"]:
                        self.assertLessEqual(size / ns, 8 * 128 / 130)
                        self.assertIn(f"{size / ns:.6f} GB/s", output)
                        met &= ns <= size * 650 // (512 * 8)
                    self.assertEqual(data["rate_gate"], "PASS" if met else "FAIL")
                    below |= not met
                elif name == "pcie-native.sof":
                    self.assertEqual(data["smoke_bytes_each"], 4)
                elif name == "pcie-pio.sof":
                    self.assertTrue(data["state_restored"])
                    self.assertEqual(len(data["sweeps"]), 2)
                    for sweep in data["sweeps"]:
                        self.assertTrue(sweep["restored"])
                        self.assertEqual(sweep["patterns"], sweep["bar2_readback"])
                else:
                    self.assertEqual(name, "pcie-dma.sof")
                    self.assertEqual(data["bytes_per_direction"], 16 * 1024**2)
                    for phase in ("H2C", "C2H", "DUPLEX"):
                        self.assertEqual(len(data[phase]), 3)
                        for ns, wall in data[phase]:
                            self.assertTrue(0 < ns < wall)
                            rate = data["bytes_per_direction"] / ns
                            self.assertLessEqual(rate, 8 * 128 / 130)
                            total = rate * (2 if phase == "DUPLEX" else 1)
                            self.assertIn(f"{total:.6f} GB/s total", output)
        complete = all(x["status"] == "PASS" for x in current["images"].values())
        self.assertEqual(current["status"], "INCOMPLETE" if not complete else "BELOW_TARGET" if below else "PASS")


    def test_final_table_after_simulation_uses_live_rates(self):
        self.cell("settings")
        receipt = CELLS["save-results"]["outputs"][0]
        run = receipt["metadata"]["hawkeye"]
        self.env.update(run=run, images=run["images"], hosts=run["hosts"])
        for key in ("figures", "pio-results", "trial-rates", "rates-plot", "bandwidth-calculation",
                    "sim-results", "sim-plot"):
            self.cell(key)
        self.assertEqual(self.cell("save-results").strip(), "".join(receipt["data"]["text/plain"]).strip())

    def test_measurements_come_from_current_records(self):
        self.cell("settings")
        self.env.update(images={"native.svf": {"status": "PASS", "measurements": {
            "status_word": "0x00007E4F", "samples": 30}, "link_actual": "gen3x2"}},
                        hosts={"native.svf": {"transfer": "BLOCKED", "reason": "no mapping"}})
        self.assertIn("0x00007E4F", self.cell("native-word"))
        self.assertIn("BLOCKED no mapping", self.cell("transfer-results"))
        self.assertIn("Hardware scatter throughput unmeasured", self.cell("transfer-results"))


if __name__ == "__main__":
    unittest.main()
