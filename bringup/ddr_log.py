"""Validate one captured ddr4_probe/read_memory_stress.tcl run offline."""

import re

TARGET = {"A": 4096, "B": 16384}
REFERENCE = {"1600": 200_000_000, "2400t": 300_000_000}
SAMPLE = re.compile(
    r"BANK_([AB])_STRESS rate=(1600|2400t) elapsed_ms=([0-9]+) "
    r"verified_mib=([0-9]+) expected_mib=([0-9]+) "
    r"status=(0x[0-9A-Fa-f]{2}) reference_hz=([0-9]+)"
)


def parse(text):
    """Return the final A/B samples or raise ValueError. No hardware access."""
    # The Tcl script prints these details one line after the failing status.
    failure = re.search(r"(?m)^[ \t]*BANK_[AB]_STRESS_ERROR\b.*", text)
    if failure:
        raise ValueError(failure.group().strip())

    banks = {}
    rate = None
    next_bank = "A"
    last_ms = -1
    complete = marked = False
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if re.match(r"(Info|Warning)( \(\d+\))?:", line):
            if re.search(r"\b(unsuccessful|failed|[1-9][0-9]* errors?)\b", line, re.I):
                raise ValueError("Quartus reported a failure")
            if banks and line.startswith(("Info: Running ", "Info: Command:")):
                raise ValueError("Expected a single DDR stress run")
            if line.startswith("Info: Quartus(args):"):
                if rate is not None:
                    raise ValueError("Expected a single DDR stress run")
                rate = line.split(":", 2)[2].strip()
            continue
        if marked:
            raise ValueError(f"Unexpected data after DDR pass marker at line {number}")
        if line.startswith("HAWKEYE_FULL_SPAN_PASS"):
            if not complete or line != f"HAWKEYE_FULL_SPAN_PASS {rate}":
                raise ValueError(f"Premature or mismatched DDR pass marker at line {number}")
            marked = True
            continue
        sample = SAMPLE.fullmatch(line)
        if not sample:
            raise ValueError(f"Invalid DDR log line {number}: {line[:160]}")
        bank, profile, elapsed, verified, expected, status, hz = sample.groups()
        if complete or bank != next_bank or int(elapsed) < last_ms:
            raise ValueError(f"Out-of-order DDR samples or multiple runs at line {number}")
        if rate and profile != rate:
            raise ValueError(f"DDR profile changed at line {number}")
        rate = profile
        next_bank = "B" if bank == "A" else "A"
        last_ms = int(elapsed)
        mib, flags, reference = int(verified), int(status, 16), int(hz)
        previous = banks.get(bank, {})
        if int(expected) != TARGET[bank] or not previous.get("verified_mib", 0) <= mib <= TARGET[bank]:
            raise ValueError(f"Bank {bank} invalid DDR coverage at line {number}")
        # Permit startup before calibration. Ready (E1) and pass (E5) must stick.
        if (flags not in (0x00, 0x80, 0xC0, 0xE0, 0xE1, 0xE5)
                or flags < previous.get("status", 0) or (mib and flags < 0xE1)):
            raise ValueError(f"Bank {bank} failed or lost readiness at line {number} ({status})")
        if flags & 0x40 and abs(reference - REFERENCE[rate]) * 100 > REFERENCE[rate]:
            raise ValueError(f"Bank {bank} DDR reference outside 1% at line {number}")
        if flags == 0xE5 and mib != TARGET[bank]:
            raise ValueError(f"Bank {bank} reported pass before full coverage at line {number}")
        banks[bank] = {"verified_mib": mib, "reference_hz": reference, "status": flags}
        complete = bank == "B" and flags == 0xE5 and banks["A"]["status"] == 0xE5

    if not marked:
        raise ValueError("Incomplete DDR run. Expected both banks and HAWKEYE_FULL_SPAN_PASS")
    return {"status": "PASS", "rate": rate, "banks": banks}
