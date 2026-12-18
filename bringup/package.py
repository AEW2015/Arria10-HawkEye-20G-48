#!/usr/bin/env python3
"""Create a reproducible release archive using the two prepared images."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import hawkeye


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("images", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    root = Path(__file__).resolve().parent
    name = f"hawkeye-bringup-v{hawkeye.VERSION}"
    args.output.mkdir(parents=True, exist_ok=True)
    archive = args.output / (name + ".zip")
    files = {file: (root / file).read_bytes() for file in
             ("README.md", "HawkEye.ipynb", "hawkeye.py", "pcie.py", "test_hawkeye.py", "test_pcie.py")}
    for profile in hawkeye.SHA256:
        files[f"images/{profile}.svf"] = hawkeye.image(profile, args.images)
    files["SHA256SUMS"] = "".join(f"{sha256(data).hexdigest()}  {path}\n"
                                    for path, data in files.items()).encode()
    with ZipFile(archive, "w") as kit:
        for path, data in files.items():
            info = ZipInfo(f"{name}/{path}")
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            kit.writestr(info, data, compress_type=ZIP_DEFLATED, compresslevel=9)
    checksum = f"{sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n"
    (args.output / "SHA256SUMS").write_text(checksum, encoding="ascii")
    print(checksum, end="")


if __name__ == "__main__":
    main()
