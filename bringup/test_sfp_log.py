"""Exercise the offline SFP+ reader with synthetic read_status.tcl logs."""

import unittest

if __package__:
    from .sfp_log import parse
else:
    from sfp_log import parse


ROWS = [
    "SFP_GCK0_REFERENCE pin=W24 frequency_hz=156252160",
    *(f"SFP_STATUS {i:02d} J17=0xBBF0 J18=0xBBF0" for i in range(50)),
    f"SFP_FIRST_ERROR J17={0:020X} J18={0:020X}",
    "SIMULTANEOUS_LINK_GOOD_SAMPLES 50/50",
]
RUN = "\n".join(ROWS) + "\n"


class SfpLog(unittest.TestCase):
    def test_success(self):
        full = ("Info: Running Quartus Prime Signal Tap\n" + RUN +
                "Info: Quartus Prime Signal Tap was successful. 0 errors, 0 warnings\n")
        self.assertEqual(parse(full.replace("\n", "\r\n")), {
            "status": "PASS", "reference_hz": 156252160, "good": 50,
            "first_error": {"J17": "0" * 20, "J18": "0" * 20}})
        for hz in (154687500, 157812500):
            text = RUN.replace("156252160", str(hz)).replace("BBF0", "B370")
            self.assertEqual(parse(text)["reference_hz"], hz)

    def test_reject_partial_mixed_or_failed(self):
        for text in ("", RUN + RUN, RUN + "Error (1): failed", RUN + "Info: Running another test",
                     RUN + "Info: Quartus was unsuccessful. 1 error, 0 warnings",
                     "unknown\n" + RUN, RUN.replace("49 J17", "48 J17"),
                     RUN.replace("W24", "W23"), RUN.replace("50/50", "49/50"),
                     RUN.replace("156252160", "154687499"), RUN.replace("156252160", "157812501")):
            self.assertRaises(ValueError, parse, text)
        for row in ROWS:
            self.assertRaises(ValueError, parse, RUN.replace(row, ""))

    def test_both_cages(self):
        for port in ("J17", "J18"):
            for bit in range(16):
                if (0xB370 | 0x440F) & (1 << bit):
                    word = 0xBBF0 ^ (1 << bit)
                    bad = RUN.replace(f"{port}=0xBBF0", f"{port}=0x{word:04X}", 1)
                    self.assertRaisesRegex(ValueError, port, parse, bad)
            bad = RUN.replace(f"{port}={0:020X}", f"{port}={1:020X}")
            self.assertRaises(ValueError, parse, bad)


if __name__ == "__main__":
    unittest.main()
