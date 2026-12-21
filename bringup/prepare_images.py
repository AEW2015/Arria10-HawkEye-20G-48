#!/usr/bin/env python3
"""Prepare eight Quartus 26.3 SRAM SVFs for openFPGALoader from a raw directory."""

import argparse
import hashlib
from pathlib import Path


# USERCODE and SHA-256 of the complete ASCII configuration TDI vector.
IMAGES = {
    "clock": ("153B8566", "9ec9ba6a0f897438ab9623f74239afee8923a91dd64cae28aaf91b5095776fea"),
    "ddr1600": ("153381AF", "bc5b6b5240c0baf6c5905e7f6da163cbad30942d7769429b75da0ededfad1506"),
    "ddr2400t": ("1532FF7F", "0fd9303be69560b067683c7e2021497148dc7758e4dd9910bb506ecad51fefc8"),
    "pcie-pio": ("15516F66", "daca58ceb395587d9f215574fa1944688cbd5a7ccdd0d1e45ec790ebc6bb2f6e"),
    "pcie-dma": ("15383554", "8bda1126c78a0b36b48f4f37eb22f52d854771f0c41893d1e6ee1f92007ba0cd"),
    "pcie-native": ("153CC231", "403386111ddab1d7615c5b21c40209d9f21404fcde04e8fd4f31d0c7dcd8c989"),
    "sfp": ("1542745A", "5ee1ac4cd58d0ff9baf662130b58640436f20e3dca012fd20d60b05fde865b63"),
    "native": ("15407939", "7ff5c8a1bf878146ab9c9734e89e23db78f8e68038571e5ea04a690b9f72e95a"),
}
CONFIG_BITS = 189710384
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
    metadata = [s for s in comments if s.startswith(("!Device", "!NOTE", "!Quartus"))]
    if (metadata != ["!Quartus Prime SVF converter 26.3", "!Device #1: 10AX048E4",
                     f'!NOTE "USERCODE" "{usercode}";', f'!NOTE "CHECKSUM" "{usercode}";']
            or not any(s.startswith("!Copyright") for s in comments)):
        raise ValueError(f"{source} lacks the expected {name} image metadata")
    if commands[:len(BEFORE)] != BEFORE or commands[len(BEFORE) + 1:] != AFTER:
        raise ValueError(f"{source} has an unexpected programming or status sequence")
    data = commands[len(BEFORE)]
    prefix = f"SDR {CONFIG_BITS} TDI ("
    if (not data.startswith(prefix) or not data.endswith(");")
            or len(data) != len(prefix) + CONFIG_BITS // 4 + 2
            or hashlib.sha256(data[len(prefix):-2].encode("ascii")).hexdigest() != digest):
        raise ValueError(f"{source} does not match the validated {name} configuration data")
    return "\n".join(comments + START + commands + END + [""]).encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path, help="Directory of <design>.svf files, or the legacy clock SVF")
    parser.add_argument("native", type=Path, nargs="?", help="Native SVF for the legacy two-file command")
    parser.add_argument("output", type=Path, help="Destination directory for normalized SVFs")
    args = parser.parse_args()
    try:
        args.output.mkdir(parents=True, exist_ok=True)
        sources = ({name: args.raw / f"{name}.svf" for name in IMAGES}
                   if args.native is None else {"clock": args.raw, "native": args.native})
        for name, source in sources.items():
            result = prepare(source, name)
            path = args.output / f"{name}.svf"
            path.write_bytes(result)
            print(f"{hashlib.sha256(result).hexdigest()}  {path}")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
