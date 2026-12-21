"""Check a single saved sfp_gck0_156 read_status.tcl run offline."""

import re

SAMPLE = re.compile(r"SFP_STATUS ([0-9]{2}) J17=0x([0-9A-Fa-f]{4}) J18=0x([0-9A-Fa-f]{4})")
FIRST = re.compile(r"SFP_FIRST_ERROR J17=([0-9A-Fa-f]{20}) J18=([0-9A-Fa-f]{20})")
PORTS = ("J17", "J18")


def parse(text):
    """Return verified paired samples or raise ValueError. A log cannot prove its origin."""
    rows = []
    headers = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if re.match(r"(Info|Warning)( \([0-9]+\))?:", line):
            if line.startswith(("Info: Running ", "Info: Command:")):
                kind = line.split()[1]
                if rows or kind in headers:
                    raise ValueError("Expected a single Signal Tap run")
                headers.add(kind)
            if re.search(r"\b(unsuccessful|failed|[1-9][0-9]* errors?)\b", line, re.I):
                raise ValueError("Quartus reported a failure")
            continue
        rows.append(line)

    if len(rows) != 53:
        raise ValueError("Expected one W24 reading, 50 paired samples, first errors and summary")
    reference = re.fullmatch(r"SFP_GCK0_REFERENCE pin=W24 frequency_hz=([0-9]{9})", rows[0])
    if not reference or not 154_687_500 <= int(reference[1]) <= 157_812_500:
        raise ValueError("Expected W24 within 1% of 156.25 MHz")

    for index, line in enumerate(rows[1:51]):
        sample = SAMPLE.fullmatch(line)
        if not sample or int(sample[1]) != index:
            raise ValueError(f"Expected SFP_STATUS {index:02d} for both cages")
        for port, word in zip(PORTS, sample.group(2, 3)):
            flags = int(word, 16)
            if flags & 0xB370 != 0xB370 or flags & 0x440F:
                raise ValueError(f"{port} failed sample {index:02d} with status 0x{word}")

    first = FIRST.fullmatch(rows[51])
    if not first or any(int(word, 16) for word in first.groups()):
        raise ValueError("Expected zero first-error captures on J17 and J18")
    if rows[52] != "SIMULTANEOUS_LINK_GOOD_SAMPLES 50/50":
        raise ValueError("Expected 50/50 simultaneous good samples")
    return {"status": "PASS", "reference_hz": int(reference[1]), "good": 50,
            "first_error": dict(zip(PORTS, first.groups()))}
