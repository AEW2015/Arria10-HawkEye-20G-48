"""Check one saved dma_smoke --sg-write run without accessing a device."""

import re


# Match pcie_probe/dma_smoke.c, including its decimal GB/s and printf precision.
GB_S_PER_LANE = 8 * (128 / 130) / 8  # Gen3, one direction after line encoding
PAYLOAD = 96 * 1024 * 1024
PASS = "HAWKEYE_SG_C2H_80_PERCENT_PASS"
MISS = "Scatter DMA integrity passed, but the 80% target was missed in at least one trial"
HEADER = re.compile(
    r"HAWKEYE_SG_LINK gen=3 lanes=([1248]) mps=(128|256|512|1024|2048|4096) "
    r"tlp_bytes=(128|256) ceiling_GB_s=([0-9]+\.[0-9]{6})"
)
TRIAL = re.compile(
    rf"HAWKEYE_SG_C2H trial=([123]) descriptors=64 sweeps=32 bytes={PAYLOAD} "
    r"elapsed_ns=([1-9][0-9]{0,18}) GB_s=([0-9]+\.[0-9]{6}) "
    r"efficiency_pct=([0-9]+\.[0-9]{3}) integrity=PASS"
)


def parse(text):
    """Validate stdout with optional stderr. Log contents cannot establish hardware provenance."""
    lines = [line for line in text.splitlines() if line.strip()]
    # Redirected stderr can precede buffered stdout when the target is missed.
    if lines and lines[0] == MISS:
        lines.append(lines.pop(0))
    if len(lines) not in (4, 5):
        raise ValueError("Supply the output of exactly one scatter run with three trials")
    header = HEADER.fullmatch(lines[0])
    if not header:
        raise ValueError("Expected a native Gen3 x1, x2, x4 or x8 scatter link header")
    lanes, mps, tlp = map(int, header.group(1, 2, 3))
    ceiling = GB_S_PER_LANE * lanes
    if tlp != min(256, mps) or header[4] != f"{ceiling:.6f}":
        raise ValueError("Inconsistent scatter payload size or link ceiling")

    trials = []
    for number, line in enumerate(lines[1:4], 1):
        row = TRIAL.fullmatch(line)
        if not row or int(row[1]) != number:
            raise ValueError(f"Expected integrity-checked 96 MiB scatter trial {number}")
        ns = int(row[2])
        rate = PAYLOAD / ns  # bytes/ns equals decimal GB/s
        pct = 100 * rate / ceiling
        if ns >= 1 << 63 or pct > 100 or row[3] != f"{rate:.6f}" or row[4] != f"{pct:.3f}":
            raise ValueError(f"Invalid timing, rate or efficiency in trial {number}")
        trials.append(dict(trial=number, elapsed_ns=ns, gb_s=rate, efficiency_pct=pct))

    passed = all(row["efficiency_pct"] >= 80 for row in trials)
    if (passed and lines[4:] != [PASS]) or (not passed and lines[4:] not in ([], [MISS])):
        raise ValueError("Scatter completion marker missing or inconsistent with trial rates")
    return {"source": "Imported scatter log, physical origin unverified",
            "lanes": lanes, "ceiling_gb_s": ceiling,
            "status": "PASS" if passed else "FAIL", "mps": mps, "tlp_bytes": tlp, "trials": trials}
