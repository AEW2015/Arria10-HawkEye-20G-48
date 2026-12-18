"""One matching SRAM artifact per test. Functions taking fd require hawkeye.reserve()."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import tempfile
import time

if __package__:
    from . import ddr_log, ddr_test, hawkeye as hw, interfaces, prepare_images, programmers, sfp_log
else:
    import ddr_log, ddr_test, hawkeye as hw, interfaces, prepare_images, programmers, sfp_log


DIGESTS = {
  "clock.sof": "5bcee8b239f30b8d31e400e685d33c209ef39a00d6c973b455dcee1b15dc06ce",
  "clock.svf": "96747a765d7719cc6cfa0480115acd4d3513e39dfaded9f612ad025d81aec76a",
  "ddr1600.sof": "cff86f99e7f1570cef9ca6d77e52873526883ec83c88f76ece8a1a3d986bdc2e",
  "ddr1600.svf": "c229e2f6d4e4cc85a85348d82945bab344cc52b12b9a566d193f2a6761645c6f",
  "ddr2400t.sof": "d3141cb3264cf13b95d4c8a98f87d917acf379007aaa03e656144d60e7945bc8",
  "ddr2400t.svf": "d31d7746cbe48033a1c1c70ee2e870c0c8a232debb6660391e8ddbeb14623099",
  "native.sof": "09e36359a15b78931f86d10afa7df67ea8441f85c68e274f9e423f3d15454c67",
  "native.svf": "90414f44a67155e3f2bc8b79db421f605e08224a4142f698384a481a398fc192",
  "pcie-dma.sof": "b5c70a162ed6f0b1a2d765f25749be5db860d68cd2139cf9cbe156bf47c26c3a",
  "pcie-dma.svf": "e1deeb6701e8dffa5ad491bca8482c97e591e1062448f03c830cdc0d59b94951",
  "pcie-native.sof": "5e20e507a20ee18531db2f90f3fc451cd09eb36cc1c43d5a9913efbdfb1e538f",
  "pcie-native.svf": "10380fd9d1e1fb722bfcceac334bf895389a1a06499f355fae27611db147db22",
  "pcie-pio.sof": "691214470eea32c4e89047cec9461352af624599dc96b0557a3e05cfd47df958",
  "pcie-pio.svf": "5418a68829fe1952a89991159f94691d29a2c87b4f7e212d2a7162168303825b",
  "sfp.sof": "702a05806ce0c1c9d5bc54effb4666b3d7df89570e074db19acd38ba03abd00c",
  "sfp.svf": "b4560a9f8be460957a50baf8646aba654ffbde82b8333e3bc1dc54e05948078a"
}

# A worker process serves exactly one cell and one programming backend.
CONFIG = None
TARGET = "gen3x8"


def event(phase, detail, **fields):
    print(detail, flush=True)


def configure(config, notify, link="gen3x8"):
    global CONFIG, TARGET, event
    programmers.apply(config)
    CONFIG, TARGET, event = config, link, notify


def image(name, directory=None):
    if name not in DIGESTS:
        raise ValueError("Unknown SRAM image")
    data = ((directory or hw.IMAGES) / name).read_bytes()
    if sha256(data).hexdigest() != DIGESTS[name]:
        raise OSError("Wrong SHA-256 for " + name)
    return data


def inventory():
    rows = {}
    for name, digest in DIGESTS.items():
        try:
            size = len(image(name))
            rows[name] = dict(status="PASS", bytes=size, sha256=digest)
        except OSError as exc:
            rows[name] = dict(status="ERROR", problem=str(exc))
    return rows


def selected_file(design):
    if CONFIG is None:
        raise RuntimeError("Choose the programming tool before using the cable")
    return programmers.select(CONFIG, design)


def resident_peripheral(fd):
    """Identify an already loaded peripheral using only physical JTAG USERCODE."""
    if CONFIG is None:
        raise RuntimeError("Choose the programming tool before using the cable")
    codes = {name: prepare_images.IMAGES[name][0] for name in ("clock", "ddr1600", "ddr2400t", "sfp")}
    if len({v[0] for v in prepare_images.IMAGES.values()}) != len(prepare_images.IMAGES):
        raise hw.CheckFailed("Ambiguous release USERCODE")
    cable = hw.cable()
    if CONFIG["preferred"] == "quartus":
        script = Path(__file__).with_name("probe_native.tcl")
        text = ddr_test.quartus_stp(script, ["usercode"], cable, fd)
        if hw.cable() != cable:
            raise OSError("USB-Blaster changed during USERCODE read")
        rows = [s.strip() for s in text.splitlines() if s.strip().startswith("HAWKEYE_")]
        for name, code in codes.items():
            if rows == ["HAWKEYE_USERCODE " + code]:
                return name
    elif CONFIG["preferred"] == "openFPGALoader":
        # SVF playback reports a comparison, so check each allowed value explicitly.
        with tempfile.TemporaryDirectory(prefix="hawkeye-") as directory:
            path = Path(directory) / "usercode.svf"
            for name, code in codes.items():
                path.write_text(hw.START + "SIR 10 TDI (007);\n"
                                f"SDR 32 TDI (FFFFFFFF) TDO ({code}) MASK (FFFFFFFF);\n" + hw.END,
                                encoding="ascii")
                try:
                    hw.play(path, cable, pass_fds=(fd,))
                except hw.CheckFailed:
                    continue
                finally:
                    if hw.cable() != cable:
                        raise OSError("USB-Blaster changed during USERCODE read")
                return name
    raise hw.CheckFailed("Cannot verify a resident HawkEye peripheral USERCODE")


def probe(profile, fd):
    if CONFIG["preferred"] == "quartus":
        if __package__:
            from . import quartus_probe
        else:
            import quartus_probe
        return quartus_probe.read(profile, hw.cable(), fd, link=TARGET)
    row = dict(passed=[], link_target=TARGET)
    hw.check_locked(profile, None, row, fd)
    return row["measurements"]


def check_native(fd):
    measurements = probe("native", fd)
    if measurements.get("samples") != 30:
        raise hw.CheckFailed("Incomplete native link check")
    return measurements


def load(name, fd, *, calibration=False, expected=None):
    design, fmt = name.split(".")
    if name != selected_file(design):
        raise ValueError("Refusing to switch programmers within a test")
    data = image(name)
    cable = hw.cable()
    if expected is not None and cable != expected:
        raise OSError("USB-Blaster changed before calibration")
    if fmt == "sof":
        hardware = hw.quartus_cable(cable, fd)
    else:
        hw.check_locked(None, None, {"passed": []}, fd)
    label = "Calibrating with " if calibration else "Programming "
    with tempfile.TemporaryDirectory(prefix="hawkeye-") as tmp:
        path = Path(tmp) / name
        if any(c in str(path) for c in ";@"):
            raise ValueError("Choose a temporary directory without Quartus delimiters")
        path.write_bytes(data)
        event("load", label + name, filename=name, calibration=calibration)
        if fmt == "sof":
            hw.program_sof(path, hardware, cable, fd)
        else:
            hw.play(path, cable, timeout=1200, pass_fds=(fd,))
    time.sleep(2)
    if cable != hw.cable():
        raise OSError("USB-Blaster changed during configuration")
    return cable


def program_pcie(name, fd):
    design = name.split(".")[0]
    if design not in ("native", "pcie-native", "pcie-dma", "pcie-pio"):
        raise ValueError("Expected a PCIe design")
    started = datetime.now(timezone.utc).isoformat()
    cable = load(name, fd)
    event("link", "Checking 30 consecutive link samples", filename=name)
    if design == "native":
        measurements = check_native(fd)
    else:
        native = design == "pcie-native"
        script = ddr_test.PROJECTS / "pcie_probe/read_link.tcl"
        text = ddr_test.quartus_stp(script, ["native"] if native else [], cable, fd)
        measurements = interfaces.parse_link(text, native, TARGET)
    return dict(start=started, sha256=DIGESTS[name], measurements=measurements)


def peripheral(name, fd, row):
    """Leave the selected design resident after unwinding any temporary clocks."""
    design = name.split(".")[0]
    if design not in ("clock", "ddr1600", "ddr2400t", "sfp"):
        raise ValueError("Expected a clock, memory or SFP+ design")
    cable = load(name, fd)
    if design == "clock":
        event("measure", "Reading the Si5338 ID twice")
        row["measurements"] = probe("clock", fd)
        return

    samples, latest = [], {}

    def sample(line):
        match = ddr_log.SAMPLE.fullmatch(line.strip())
        if match:
            bank, _, elapsed, mib, expected, status, hz = match.groups()
            samples.append(dict(bank=bank, elapsed_ms=int(elapsed), verified_mib=int(mib),
                                expected_mib=int(expected), status=int(status, 16), reference_hz=int(hz)))
            latest[bank] = int(mib)
            event("measure", "DDR4 write and readback", banks=dict(latest))
        sfp = sfp_log.SAMPLE.fullmatch(line.strip())
        if sfp:
            event("measure", "Sampling J17 and J18", samples=int(sfp[1])+1)

    event("measure", "Saving and setting the temporary Si5338 clocks")
    with ddr_test.clock_profile(design, cable, fd, row, on_line=sample) as read:
        if design == "sfp":
            # The transceivers must come out of reset with CLK1 already running.
            if load(name, fd, calibration=True, expected=cable) != cable:
                raise OSError("Cable changed before calibration")
        event("measure", "Reading live hardware counters")
        result = read()
        event("clocks", "Restoring the original Si5338 settings")
    if design == "sfp":
        row["measurements"] = sfp_log.parse(result)
    else:
        parsed = ddr_log.parse(result)
        if parsed["rate"] != design[3:]:
            raise hw.CheckFailed("DDR readback profile does not match " + name)
        row.update(parsed, samples=samples)
