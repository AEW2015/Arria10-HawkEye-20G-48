"""Offline DDR log checks with synthetic Tcl output."""

import unittest

if __package__:
    from .ddr_log import parse
else:
    from ddr_log import parse


RUN = """Info: Running Quartus Prime Signal Tap
Info: Quartus(args): 1600
BANK_A_STRESS rate=1600 elapsed_ms=4 verified_mib=4096 expected_mib=4096 status=0xE5 reference_hz=200000000
BANK_B_STRESS rate=1600 elapsed_ms=8 verified_mib=235 expected_mib=16384 status=0xE1 reference_hz=200002560
BANK_A_STRESS rate=1600 elapsed_ms=3015 verified_mib=4096 expected_mib=4096 status=0xE5 reference_hz=200000000
BANK_B_STRESS rate=1600 elapsed_ms=3020 verified_mib=16384 expected_mib=16384 status=0xE5 reference_hz=200002560
HAWKEYE_FULL_SPAN_PASS 1600
Info: Quartus Prime Signal Tap was successful. 0 errors, 0 warnings
"""


class TestDdrLog(unittest.TestCase):
    def test_complete(self):
        self.assertEqual(parse(RUN), {"status": "PASS", "rate": "1600", "banks": {
            "A": {"verified_mib": 4096, "reference_hz": 200000000, "status": 0xE5},
            "B": {"verified_mib": 16384, "reference_hz": 200002560, "status": 0xE5},
        }})
        other = RUN.replace("1600", "2400t").replace("reference_hz=2", "reference_hz=3")
        self.assertEqual(parse(other)["rate"], "2400t")

    def test_reject_bad_sample(self):
        for before, after in (
            ("rate=1600", "rate=2400t"), ("PASS 1600", "PASS 2400t"),
            ("BANK_B", "BANK_A"), ("elapsed_ms=3015", "elapsed_ms=1"),
            ("verified_mib=16384", "verified_mib=16383"), ("expected_mib=4096", "expected_mib=1"),
            ("0xE5", "0xE7"), ("0xE1", "0xE9"), ("0xE1", "0xF1"),
            ("200002560", "203000000"), ("200000000", "197999999"),
            ("status=", "flags="), ("0xE1", "0xE5"),
        ):
            with self.subTest(before=before, after=after), self.assertRaises(ValueError):
                parse(RUN.replace(before, after, 1))

    def test_regression(self):
        lines = RUN.splitlines()[2:]
        a = lines[0].replace("elapsed_ms=4", "elapsed_ms=9")
        b = lines[1].replace("elapsed_ms=8", "elapsed_ms=10")
        for pair in ((a, b.replace("=235 ", "=234 ")), (a, b.replace("0xE1", "0xE0")),
                     (a.replace("0xE5", "0xE1"), b)):
            with self.assertRaises(ValueError):
                parse("\n".join(lines[:2] + list(pair) + lines[2:]))

    def test_missing_or_extra_data(self):
        for text in ("", "HAWKEYE_FULL_SPAN_PASS 1600", RUN.split("HAWKEYE")[0],
                     RUN + RUN, RUN + "Error: failed", RUN + "Info: Quartus was unsuccessful. 1 error", RUN + "HAWKEYE_FULL_SPAN_PASS 1600"):
            with self.assertRaises(ValueError):
                parse(text)

    def test_first_fault(self):
        detail = "BANK_B_STRESS_ERROR burst_address=0x00000011 failed_words=0x00000002"
        with self.assertRaisesRegex(ValueError, detail):
            parse(RUN.split("HAWKEYE")[0].replace("0xE1", "0xE9") + detail + "\nError: failed")
