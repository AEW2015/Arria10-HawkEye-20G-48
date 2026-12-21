"""Read a release image through Quartus while the caller holds the cable lock."""

from pathlib import Path
import re

if __package__:
    from . import ddr_test, hawkeye as hw
else:
    import ddr_test
    import hawkeye as hw


SCRIPT = Path(__file__).with_name("probe_native.tcl")


def read(profile, selected, fd, link="gen3x8"):
    if profile not in ("clock", "native") or link not in ("gen3", *hw.LINKS):
        raise ValueError("Unknown HawkEye profile or link")
    user = f"{hw.USERCODE[profile]:08X}"
    signature = f"{hw.SIGNATURE[profile]:08X}"
    output = ddr_test.quartus_stp(SCRIPT, [profile, "0x" + user, "0x" + signature], selected, fd)
    rows = [s.strip() for s in output.splitlines() if s.strip().startswith("HAWKEYE_")]
    if rows[:1] != [f"HAWKEYE_ID {user} {signature}"]:
        raise hw.CheckFailed("Missing or unexpected Quartus USERCODE and signature")
    result = dict(idcode=f"0x{hw.IDCODE:08X}", usercode="0x" + user, signature="0x" + signature)
    if profile == "clock":
        if len(rows) != 3:
            raise hw.CheckFailed("Expected two fresh Si5338 reads")
        for i, row in enumerate(rows[1:]):
            value = re.fullmatch(rf"HAWKEYE_REG2 {i} ([0-9A-F]{{2}})", row)
            if not value or int(value[1], 16) & 0x3f != hw.REG2_LOW6:
                raise hw.CheckFailed("Unexpected Si5338 register 2")
        result.update(reg2_low6=f"0x{hw.REG2_LOW6:02X}", reads=2)
    else:
        allowed = [v for k, v in hw.LINKS.items() if k.startswith("gen3")] if link == "gen3" else [hw.LINKS[link]]
        for word in allowed:
            if rows[1:] == [f"HAWKEYE_LINK {i} {word:08X}" for i in range(hw.NATIVE_SAMPLES)]:
                result.update(status_word=f"0x{word:08X}", samples=hw.NATIVE_SAMPLES)
                break
        else:
            raise hw.CheckFailed(f"Expected 30 matching {link} L0 samples in Quartus")
    return result
