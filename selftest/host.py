"""Read-only Linux checks around a HawkEye self-test SRAM load."""

from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if HERE.is_dir() and not (HERE / "pcie.py").is_file():
    # In a checkout the shared checker lives in bringup. Kits put it here.
    sys.path.insert(0, str(HERE.parent / "bringup"))
import pcie


BOOT = Path("/proc/sys/kernel/random/boot_id")
KNOWN = {identity for identity, _ in pcie.PROFILES.values()}
MISSING = ("Linux has no verified local HawkEye function. For USB-only use check the PCIe host "
           "separately. If a local card is expected, arrange a targeted rescan of the idle port "
           "or a controlled warm reboot with the FPGA configured.")


def idle(device, command):
    if (device / "driver").is_symlink() or int((device / "enable").read_text()) != 0:
        raise RuntimeError(f"{device.name} has a bound driver or active PCI user")
    if command & 5:
        raise RuntimeError(f"{device.name} has PCI I/O or bus mastering enabled")


def preflight():
    """Return an idle slot or USB_ONLY. Refuse ambiguous or unsafe loads."""
    try:
        boot = BOOT.read_text().strip()
        if not boot:
            raise RuntimeError("Missing Linux boot ID")
        try:
            devices = list(pcie.PCI.iterdir())
        except FileNotFoundError:  # Kernels built without PCI.
            devices = []
        matches = [d for d in devices if pcie.BDF.fullmatch(d.name) and pcie.cached_id(d) in KNOWN]
        if not matches:
            return dict(status="USB_ONLY", boot_id=boot, bdf=None, upstream=None, message=MISSING)
        if len(matches) != 1:
            raise RuntimeError("Multiple HawkEye functions. Verify the board and slot before programming.")
        device = matches[0]
        port = device.resolve(strict=True).parent
        if not pcie.BDF.fullmatch(port.name) or (pcie.PCI / port.name).resolve(strict=True) != port:
            raise RuntimeError("Cannot verify the immediate upstream PCIe port")
        cached = pcie.cached_id(device)
        data = pcie.header(device)
        live = f"{int.from_bytes(data[:2], 'little'):04x}:{int.from_bytes(data[2:4], 'little'):04x}"
        if cached not in KNOWN or live not in KNOWN or data[14] & 127:
            raise RuntimeError(f"Cannot verify live HawkEye endpoint at {device.name} ({live})")
        command = int.from_bytes(data[4:6], "little")
        idle(device, command)
        return dict(status="IDLE", boot_id=boot, bdf=device.name, upstream=port.name,
                    upstream_id=pcie.cached_id(port), driver=None, command=hex(command),
                    pci_id=cached, live_id=live, message="Idle HawkEye. No BAR access or DMA.")
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Cannot verify Linux PCIe idle state. {exc}") from exc


def postflight(before, link):
    """Compare Linux with the FPGA link observation without altering either."""
    state = {}

    def warning(message):
        return dict(status="WARNING", message=message, state=state)

    try:
        if link not in pcie.GEN3_LINKS:
            return warning("No verified Gen3 width from the FPGA monitor.")
        bdf, upstream = before["bdf"], before["upstream"]
        state = pcie.check(bdf, upstream, "native", link)
        if state.get("boot_id") != before["boot_id"]:
            return warning("Cannot confirm the original Linux boot.")
        if not bdf:
            if state.get("bdf"):
                return warning("HawkEye appeared after programming. Confirm its slot before use.")
            return warning(MISSING)
        if state["status"] != "PASS":
            if not state.get("bdf") and state["status"] == "FAIL":
                return warning(MISSING)
            reason = " ".join(state["problems"])
            if state.get("live_id") != state.get("pci_id") or "BAR" in reason:
                reason += (" Linux may retain stale IDs or BARs. Keep transfers stopped. "
                           "A controlled warm reboot with the FPGA configured may be necessary.")
            return warning(reason)
        if (before["status"] != "IDLE" or state["bdf"] != bdf or state["upstream"] != upstream
                or pcie.cached_id(pcie.PCI / upstream) != before["upstream_id"]
                or state["link_actual"] != link or state["driver"]):
            return warning("PCIe slot, driver or link changed. Verify the idle endpoint.")
        idle(pcie.PCI / bdf, int(state["command"], 16))
        return dict(status="PASS", message=f"{bdf} {state['live_id']} {link} with assigned BAR0.",
                    state=state)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        return warning(f"Cannot confirm Linux PCIe state. {exc}")
