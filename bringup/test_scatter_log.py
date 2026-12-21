"""Synthetic log fixtures for the offline reader. No hardware measurements."""

import unittest

if __package__:
    from .scatter_log import parse
else:
    from scatter_log import parse


HEADER = "HAWKEYE_SG_LINK gen=3 lanes=8 mps=256 tlp_bytes=256 ceiling_GB_s=7.876923"
PASS = "HAWKEYE_SG_C2H_80_PERCENT_PASS"
MISS = "Scatter DMA integrity passed, but the 80% target was missed in at least one trial"


def trial(n, ns, rate, pct):
    return (f"HAWKEYE_SG_C2H trial={n} descriptors=64 sweeps=32 bytes=100663296 "
            f"elapsed_ns={ns} GB_s={rate} efficiency_pct={pct} integrity=PASS")


ROWS = [trial(1, 15000000, "6.710886", "85.197"),
        trial(2, 14500000, "6.942296", "88.135"),
        trial(3, 15974400, "6.301538", "80.000")]
LOG = "\n".join([HEADER, *ROWS, PASS])


def narrow_log(lanes, ceiling, limit, target):
    return "\n".join([
        f"HAWKEYE_SG_LINK gen=3 lanes={lanes} mps=256 tlp_bytes=256 ceiling_GB_s={ceiling}",
        *(trial(i, limit, target, "80.000") for i in (1, 2, 3)), PASS,
    ])


LOG_X1 = narrow_log(1, "0.984615", 127795200, "0.787692")
LOG_X2 = narrow_log(2, "1.969231", 63897600, "1.575385")
LOG_X4 = narrow_log(4, "3.938462", 31948800, "3.150769")


class TestScatterLog(unittest.TestCase):
    def test_complete(self):
        result = parse(LOG + "\n")
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["lanes"], 8)
        self.assertAlmostEqual(result["ceiling_gb_s"], 7.876923077)
        self.assertIn("unverified", result["source"])
        self.assertEqual((result["mps"], result["tlp_bytes"]), (256, 256))
        self.assertEqual([t["trial"] for t in result["trials"]], [1, 2, 3])
        self.assertEqual(result["trials"][0]["elapsed_ns"], 15000000)
        self.assertAlmostEqual(result["trials"][0]["gb_s"], 6.7108864)
        self.assertAlmostEqual(result["trials"][0]["efficiency_pct"], 85.1968)
        self.assertEqual(parse(LOG.replace("256", "128"))["tlp_bytes"], 128)
        self.assertEqual(parse(LOG.replace("mps=256", "mps=512"))["tlp_bytes"], 256)

    def test_narrow_links(self):
        for lanes, log in ((1, LOG_X1), (2, LOG_X2), (4, LOG_X4)):
            result = parse(log)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["lanes"], lanes)
            self.assertAlmostEqual(result["ceiling_gb_s"], 0.984615385 * lanes)
            self.assertAlmostEqual(result["trials"][2]["efficiency_pct"], 80)
            header = log.splitlines()[0]
            for text in (log.replace(f"lanes={lanes}", "lanes=8"), LOG.replace(HEADER, header),
                         log.replace(header, HEADER), log.replace("gen=3", "gen=2")):
                with self.assertRaises(ValueError):
                    parse(text)

    def test_rounding_does_not_hide_a_miss(self):
        # One extra nanosecond misses the target while both printed fields stay unchanged.
        for log, limit in ((LOG, 15974400), (LOG_X1, 127795200),
                           (LOG_X2, 63897600), (LOG_X4, 31948800)):
            slow = log.replace(str(limit), str(limit + 1), 1).replace(PASS, "")
            for text in (slow, slow + MISS, MISS + "\n" + slow):
                result = parse(text)
                self.assertEqual(result["status"], "FAIL")
                self.assertLess(min(row["efficiency_pct"] for row in result["trials"]), 80)
            with self.assertRaises(ValueError):
                parse(slow + PASS)

    def test_wrong_fields(self):
        for old, new in [("gen=3", "gen=2"), ("lanes=8", "lanes=3"), ("lanes=8", "lanes=16"),
                         ("lanes=8", "lanes=1"), ("mps=256", "mps=128"),
                         ("7.876923", "7.876922"), ("trial=2", "trial=1"), ("descriptors=64", "descriptors=32"),
                         ("sweeps=32", "sweeps=16"), ("100663296", "96000000"), ("15000000", "0"),
                         ("GB_s=", "Gb_s="), ("85.197", "85.198"), ("6.710886", "6.710885"),
                         ("integrity=PASS", "integrity=FAIL"), (PASS, MISS), (PASS, "")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                parse(LOG.replace(old, new, 1))

    def test_foreign_or_incomplete_output(self):
        for text in ("", "VFIO mock\n" + LOG, LOG + "\ncleanup failed", LOG + "\n" + LOG,
                     LOG.replace(ROWS[0], ""), LOG.replace(ROWS[0], HEADER), "APP_WORKLOAD mps=256"):
            with self.assertRaises(ValueError):
                parse(text)


if __name__ == "__main__":
    unittest.main()
