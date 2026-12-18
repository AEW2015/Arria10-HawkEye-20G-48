#!/usr/bin/env python3
"""Prepare the two validated Quartus 26.3 SRAM SVFs for openFPGALoader."""

import argparse
import hashlib
from pathlib import Path


# USERCODE and SHA-256 of the complete ASCII configuration TDI vector.
IMAGES = {
    "clock": ("153B8566", "9ec9ba6a0f897438ab9623f74239afee8923a91dd64cae28aaf91b5095776fea"),
    "native": ("15407939", "7ff5c8a1bf878146ab9c9734e89e23db78f8e68038571e5ea04a690b9f72e95a"),
}
START = ["STATE RESET;", "SDR 32 TDI (FFFFFFFF) TDO (02E240DD) MASK (FFFFFFFF);"]
END = ["STATE RESET;", "RUNTEST RESET 6 TCK;"]

# Accept only the original program, configuration status and startup sequence.
BEFORE = [
    "FREQUENCY 2.40E+07 HZ;", "TRST ABSENT;", "ENDDR IDLE;", "ENDIR IRPAUSE;",
    "STATE IDLE;", "SIR 10 TDI (002);", "RUNTEST IDLE 1440000 TCK ENDSTATE IDLE;",
]
AFTER = [
    "SIR 10 TDI (004);", "RUNTEST 120 TCK;",
    f"SDR 2034 TDI ({0:0509X}) TDO ({1 << 34:0509X}) MASK ({1 << 34:0509X});",
    "SIR 10 TDI (003);", "RUNTEST 98304 TCK;", "RUNTEST 512 TCK;",
    "SIR 10 TDI (3FF);", "RUNTEST 24000 TCK;", "STATE IDLE;",
]


def prepare(source, name):
    usercode, digest = IMAGES[name]
    # Quartus wraps long hexadecimal fields with a newline and one tab.
    lines = source.read_text(encoding="ascii").replace("\n\t", "").splitlines()
    comments = [s.partition(" - ")[0] if s.startswith("!Device") else s
                for s in lines if s.startswith("!")]
    commands = [s for s in lines if not s.startswith("!")]
    if ("!Device #1: 10AX048E4" not in comments
            or f'!NOTE "USERCODE" "{usercode}";' not in comments
            or f'!NOTE "CHECKSUM" "{usercode}";' not in comments
            or not any(s.startswith("!Copyright") for s in comments)):
        raise ValueError(f"{source} lacks the expected {name} image metadata")
    if commands[:len(BEFORE)] != BEFORE or commands[len(BEFORE) + 1:] != AFTER:
        raise ValueError(f"{source} has an unexpected programming or status sequence")
    data = commands[len(BEFORE)]
    prefix = "SDR 189710384 TDI ("
    if (not data.startswith(prefix) or not data.endswith(");")
            or len(data) != len(prefix) + 189710384 // 4 + 2
            or hashlib.sha256(data[len(prefix):-2].encode("ascii")).hexdigest() != digest):
        raise ValueError(f"{source} does not match the validated {name} configuration data")
    return "\n".join(comments + START + commands + END + [""]).encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clock", type=Path)
    parser.add_argument("native", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.mkdir(parents=True, exist_ok=True)
        for name, source in (("clock", args.clock), ("native", args.native)):
            result = prepare(source, name)
            path = args.output / f"{name}.svf"
            path.write_bytes(result)
            print(f"{hashlib.sha256(result).hexdigest()}  {path}")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
