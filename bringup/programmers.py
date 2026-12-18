"""Choose a single FPGA programmer on the USB host, before using JTAG."""
import itertools
import os
from pathlib import Path
import re
import shutil
import subprocess


RUNTIME = Path(__file__).resolve().parent.parent / "runtime"
LOADERS = {"quartus": "quartus_pgm", "openFPGALoader": "openFPGALoader"}
TOOLS = (*LOADERS.values(), "jtagconfig", "quartus_stp")
DESIGNS = ("clock", "ddr1600", "ddr2400t", "pcie-pio", "pcie-dma", "pcie-native", "sfp", "native")


def _version(path):
    # Only the two loaders have a version probe. Invoking jtagconfig can claim USB.
    quartus = path.name == "quartus_pgm"
    try:
        result = subprocess.run(
            [str(path), "--version" if quartus else "-V"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=15, text=True, errors="replace", shell=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"Cannot check {path} ({exc})")
        return None
    pattern = (r"Quartus[^\n]*Programmer\s+(?:Version\s+)?(\d+\.\S+)" if quartus
               else r"openFPGALoader\s+(?:version\s+)?v?(\d+\.\S+)")
    match = re.search(pattern, result.stdout, re.I)
    if result.returncode or not match:
        print(f"Skipping {path} because its version check failed.")
        return None
    return match.group(1)


def _scan(directory, paths, names=TOOLS):
    for name in names:
        if name in paths:
            continue
        path = directory / name
        if not path.is_file() or not os.access(path, os.X_OK):
            continue
        if name in LOADERS.values():
            version = _version(path)
            if not version:
                continue
            print(f"Found {name} {version} at {path}")
        # Farm launchers use argv[0] to select a tool. Keep the symlink's name.
        paths[name] = str(path)


def choose():
    """Return JSON-compatible settings without changing PATH or accessing hardware."""
    paths = {}
    dirs = [Path(d) for d in os.environ.get("PATH", "").split(os.pathsep)
            if os.path.isabs(d)]
    dirs += [RUNTIME / "bin", RUNTIME / "altera/quartus/bin"]
    for directory in dict.fromkeys(dirs):
        _scan(directory, paths)

    while not any(name in paths for name in LOADERS.values()):
        raw = input("No programmer found. Enter a quartus_pgm or openFPGALoader path "
                    "or its bin directory (Enter cancels). ").strip()
        if not raw:
            raise RuntimeError("Cancelled before opening the cable.")
        try:
            path = Path(raw).expanduser().absolute()
            if os.pathsep in str(path):
                raise ValueError("A PATH entry cannot contain " + os.pathsep)
            if path.is_dir():
                _scan(path, paths)
            elif path.name in LOADERS.values():
                _scan(path.parent, paths, (path.name, "jtagconfig", "quartus_stp"))
            else:
                print("Use the executable name quartus_pgm or openFPGALoader.")
        except (OSError, ValueError, RuntimeError) as exc:
            print("Cannot use that path.", exc)

    available = [key for key, name in LOADERS.items() if name in paths]
    if len(available) == 2:
        choices = {"1": "quartus", "quartus": "quartus", "quartus_pgm": "quartus",
                   "quartus programmer": "quartus", "2": "openFPGALoader",
                   "openfpgaloader": "openFPGALoader"}
        while True:
            answer = input("Choose one programmer for all loads. "
                           "1 = Quartus (.sof), 2 = openFPGALoader (.svf). "
                           "Enter a number or name. ").strip().casefold()
            if answer in choices:
                preferred = choices[answer]
                break
            print("Enter 1, 2, Quartus or openFPGALoader.")
    else:
        preferred = available[0]
    print("Selected", LOADERS[preferred], "for programming.")
    return {"preferred": preferred, "paths": paths}


def apply(config):
    """Prepend the selected tool directories and reject ambiguous PATH precedence."""
    paths = config["paths"]
    if config["preferred"] not in LOADERS or LOADERS[config["preferred"]] not in paths:
        raise ValueError("Select an available programmer with programmers.choose().")
    for name, value in paths.items():
        path = Path(value)
        if (name not in TOOLS or not path.is_absolute() or path.name != name
                or os.pathsep in value or not path.is_file() or not os.access(path, os.X_OK)):
            raise ValueError(f"Unavailable or invalid tool path for {name}. Run discovery again.")
    # JSON may reorder keys. Try the at most four distinct directories in a
    # precedence order that preserves every exact executable chosen earlier.
    prefixes = dict.fromkeys(str(Path(value).parent) for value in paths.values())
    rest = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d and d not in prefixes]
    for order in itertools.permutations(prefixes):
        candidate = os.pathsep.join([*order, *rest])
        if all(shutil.which(name, path=candidate) == value for name, value in paths.items()):
            os.environ["PATH"] = candidate
            return
    raise RuntimeError("Conflicting tool directories. Run discovery again with one installation first.")


def select(config, design):
    """Return the filename for one design using the selected programmer only."""
    if design not in DESIGNS:
        raise ValueError(f"Unknown HawkEye design {design!r}")
    loader = config["preferred"]
    if loader not in LOADERS or not config["paths"].get(LOADERS[loader]):
        raise ValueError("The chosen programmer is unavailable. Run discovery again.")
    return design + (".sof" if loader == "quartus" else ".svf")
