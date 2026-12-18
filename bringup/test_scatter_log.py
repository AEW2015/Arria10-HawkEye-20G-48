"""Synthetic log fixtures for the offline reader. No hardware measurements."""

import unittest

if __package__:
    from .scatter_log import parse
else:
    from scatter_log import parse


HEADER = "HAWKEYE_SG_LINK gen=3 lanes=8 mps=256 tlp_bytes=256 ceiling_GB_s=7.876923"
ROWS = [
    f"HAWKEYE_SG_C2H trial={n} descriptors=64 sweeps=32 bytes=100663296 "
    f"elapsed_ns={ns} GB_s={rate} efficiency_pct={pct} integrity=PASS"
    for n, ns, rate, pct in [(1, 15000000, "6.710886", "85.197"),
                             (2, 14500000, "6.942296", "88.135"),
                             (3, 15974400, "6.301538", "80.000")]
]
PASS = "HAWKEYE_SG_C2H_80_PERCENT_PASS"
MISS = "Scatter DMA integrity passed, but the 80% target was missed in at least one trial"
LOG = "\n".join([HEADER, *ROWS, PASS])


class TestScatterLog(unittest.TestCase):
    def test_complete(self):
        result = parse(LOG + "\n")
        self.assertEqual(result["status"], "PASS")
        self.assertIn("unverified", result["source"])
        self.assertEqual((result["mps"], result["tlp_bytes"]), (256, 256))
        self.assertEqual([t["trial"] for t in result["trials"]], [1, 2, 3])
        self.assertEqual(result["trials"][0]["elapsed_ns"], 15000000)
        self.assertAlmostEqual(result["trials"][0]["gb_s"], 6.7108864)
        self.assertAlmostEqual(result["trials"][0]["efficiency_pct"], 85.1968)
        self.assertEqual(parse(LOG.replace("256", "128"))["tlp_bytes"], 128)
        self.assertEqual(parse(LOG.replace("mps=256", "mps=512"))["tlp_bytes"], 256)

    def test_rounding_does_not_hide_a_miss(self):
        # One extra nanosecond misses the target while both printed fields stay unchanged.
        slow = LOG.replace("15974400", "15974401").replace(PASS, "")
        for text in (slow, slow + MISS, MISS + "\n" + slow):
            result = parse(text)
            self.assertEqual(result["status"], "FAIL")
            self.assertLess(result["trials"][2]["efficiency_pct"], 80)
        with self.assertRaises(ValueError):
            parse(slow + PASS)

    def test_wrong_fields(self):
        for old, new in [("gen=3", "gen=2"), ("lanes=8", "lanes=1"), ("mps=256", "mps=128"),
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
