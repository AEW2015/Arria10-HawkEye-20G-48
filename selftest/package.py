#!/usr/bin/env python3
"""Build the portable Linux kit from the combined Quartus SVF."""
import argparse
from hashlib import sha256
from pathlib import Path
import re
import sys
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
LIB = HERE.parent / "bringup"
sys.path.insert(0, str(LIB))
from prepare_images import START, END, BEFORE, AFTER, CONFIG_BITS, IMAGES


def normalize(raw):
    lines = raw.read_text(encoding="ascii").replace("\n\t", "").splitlines()
    comments = [s.partition(" - ")[0] if s.startswith("!Device") else s
                for s in lines if s.startswith("!")]
    metadata = [s for s in comments if s.startswith(("!Device", "!NOTE", "!Quartus"))]
    if (len(metadata) != 4 or metadata[:2] != ["!Quartus Prime SVF converter 26.3",
                                              "!Device #1: 10AX048E4"]
            or not any(s.startswith("!Copyright") for s in comments)):
        raise ValueError("Expected one Quartus 26.3 10AX048E4 SRAM image")
    match = re.fullmatch(r'!NOTE "USERCODE" "([A-F0-9]{8})";', metadata[2])
    if not match or metadata[3] != f'!NOTE "CHECKSUM" "{match[1]}";':
        raise ValueError("Expected matching USERCODE and CHECKSUM")
    if match[1] in {code for code, _ in IMAGES.values()}:
        raise ValueError("Use the combined image, not a standalone diagnostic")
    commands = [s for s in lines if not s.startswith("!")]
    if commands[:len(BEFORE)] != BEFORE or commands[len(BEFORE) + 1:] != AFTER:
        raise ValueError("Unexpected programming, configuration status or startup sequence")
    vector = commands[len(BEFORE)]
    prefix = f"SDR {CONFIG_BITS} TDI ("
    if (not vector.startswith(prefix) or not vector.endswith(");")
            or len(vector) != len(prefix) + CONFIG_BITS // 4 + 2
            or not re.fullmatch("[0-9A-F]+", vector[len(prefix):-2])):
        raise ValueError("Unexpected FPGA configuration vector")
    return match[1], "\n".join(comments + START + commands + END + [""]).encode("ascii")


def archive(path, files):
    with ZipFile(path, "x") as output:
        for name, data in files.items():
            info = ZipInfo(name)
            info.external_attr = 0o100644 << 16
            output.writestr(info, data, compress_type=ZIP_DEFLATED)


def package(raw, output):
    code, data = normalize(raw)
    output.mkdir(parents=True, exist_ok=False)
    image = output / "hawkeye.svf"
    image.write_bytes(data)
    app = output / "check.pyz"
    archive(app, {
        "__main__.py": (HERE / "check.py").read_bytes(),
        "image_info.py": f'DIGEST = "{sha256(data).hexdigest()}"\nUSERCODE = "{code}"\n',
        "host.py": (HERE / "host.py").read_bytes(),
        "pcie.py": (LIB / "pcie.py").read_bytes(),
        "hawkeye.py": (LIB / "hawkeye.py").read_bytes(),
    })
    kit = output / "HawkEye-Selftest.zip"
    example = output / "expected-output.txt"
    example.write_bytes((HERE / example.name).read_bytes())
    archive(kit, {app.name: app.read_bytes(), image.name: data, example.name: example.read_bytes()})
    hashes = "".join(f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
                     for path in (image, app, example, kit))
    (output / "SHA256SUMS").write_text(hashes, encoding="ascii")
    print(f"USERCODE {code}\n{hashes}", end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path, help="SVF from quartus_cpf")
    parser.add_argument("output", type=Path, help="New release directory")
    args = parser.parse_args()
    try:
        package(args.raw, args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
