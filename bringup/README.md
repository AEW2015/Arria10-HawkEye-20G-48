# HawkEye 5B23 individual diagnostics

Start with the [current self-test](https://github.com/AEW2015/Arria10-HawkEye-20G-48/tree/main/selftest) for clocks, both
DDR4 banks and the PCIe link in one load. Use the tools here to isolate one
interface or run a separate host transfer test.

## Set up the bench

Check the PCB marking **5B23**, Arria 10 GX `10AX048E4F29E3SG`, cooling, power
and J1 orientation. Use a dedicated host. A used card may boot an unknown
design from flash. Reserve the card, slot and one USB-Blaster I (`09fb:6001`).
Close other JTAG clients, stop transfers and release any endpoint driver
before programming.

Use Linux, Python 3.9+ and openFPGALoader 0.13.1 as a regular user. On
Raspberry Pi OS 13 Trixie run `sudo apt install python3 openfpgaloader`.
For AlmaLinux see [USB setup](#optional-usb-jtag-on-almalinux-98).

From the repository root, check the JTAG chain without replacing SRAM.
Expect one TAP with ID `02E240DD`, instruction capture `01` and three
successful BYPASS scans. This check needs no image file.

```sh
cd bringup
python3 hawkeye.py
```

## Load one design

Run the remaining commands from `bringup/`. Create `images/` there and
download only your chosen file from the **bringup-v1.5.0** links below.
The source checkout omits these images. The scripts check each file's
SHA-256 before use. Keep the current self-test's `hawkeye.svf` separate.

**Each load replaces FPGA SRAM and interrupts PCIe.** DDR tests overwrite
both banks and require the [matching 4 GiB SO-DIMM](../ddr4_probe/README.md).
The 2400T test exceeds the onboard memory rating. SFP+ requires electrical
loopbacks in both J17 and J18. SOF commands also require Quartus with
Arria 10 support, `jtagconfig`, `quartus_pgm` and `quartus_stp` on PATH.

| Download to `images/` | Run on the USB host |
| --- | --- |
| [clock.svf](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v1.5.0/clock.svf) | `python3 hawkeye.py --load clock --replace-sram` |
| [native.svf](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v1.5.0/native.svf) | `python3 hawkeye.py --load native --replace-sram` |
| [ddr1600.sof](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v1.5.0/ddr1600.sof) | `python3 ddr_test.py --rate 1600 --replace-sram --overwrite-ddr` |
| [ddr2400t.sof](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v1.5.0/ddr2400t.sof) | `python3 ddr_test.py --rate 2400t --replace-sram --overwrite-ddr --allow-overclock` |
| [pcie-pio.sof](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v1.5.0/pcie-pio.sof) | `python3 interfaces.py pcie-pio --replace-sram` |
| [pcie-native.sof](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v1.5.0/pcie-native.sof) | `python3 interfaces.py pcie-native --replace-sram` |
| [pcie-dma.sof](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v1.5.0/pcie-dma.sof) | `python3 interfaces.py pcie-dma --replace-sram` |
| [sfp.sof](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/download/bringup-v1.5.0/sfp.sof) | `python3 interfaces.py sfp --replace-sram` |

## Host transfers

On the machine containing the card, run `python3 pcie.py --json` to check
the live and cached ID, both link ends and assigned BARs. Gen3 ×1, ×2, ×4
and ×8 qualify. Keep transfers stopped if Linux shows a stale ID or BAR.
On a verified idle host a controlled warm reboot with the FPGA still
configured may refresh enumeration. Check again before continuing.

Use `python3 host_test.py PROFILE --json` with the filename stem above
(`pcie-pio`, `pcie-native`, `pcie-dma` or `native`). Specify `--bdf` and
`--upstream` for a particular slot. By default this checks enumeration only.
**Add `--transfer` only for a trusted, freshly loaded matching design.**
Both native designs use `1172:a149`. PCI identity alone cannot identify the
loaded image.

* PIO requires an unbound endpoint and permission to access BAR2. It writes,
  reads and restores four scratch words.
* DMA requires [VFIO with an isolated IOMMU group](../pcie_probe/README.md#dma-smoke-test),
  `vfio-pci`, compiler and Linux headers. The [scatter test](../pcie_native/README.md#scatter-dma-benchmark)
  also needs Gen3 and at least 5 MiB of locked memory. A link pass alone
  provides no transfer measurement.

## Attended Farm benchmark

The [Farm driver sources](farm_dma/) target a dedicated x86-64 Gen3 ×8
slot at `0000:02:00.0` below Intel `8086:1905` port `0000:00:01.1`.
They require matching kernel development headers and a host that permits
the modules. The reference host lacks IOMMU isolation. Use only trusted
hardware and images under lab supervision. Loading a DMA module starts
the test and can expose host memory.

## Raspberry Pi DMA

Use a powered PCIe adapter, 64-bit Pi OS 13, matching kernel headers,
GCC, make, kmod and an ordinary account with sudo access. With the
verified `native.svf` loaded, put a copy in `images/` on the Pi. Substitute
the addresses from the first command. Use `--link gen2x1` throughout for
a 5 GT/s link.

```sh
python3 pcie.py --profile native --link gen3x1 --json
python3 pi_benchmark.py native.svf --bdf 0001:01:00.0 --upstream 0001:00:00.0 --link gen3x1
```

The second command checks prerequisites. Add `--transfer --output pi.json`
to run the [Pi driver](pi_dma/) from a terminal on a trusted card. For the
separate integrated DMA design, `pcie-dma.sof` requires DMA bus addresses
below 4 GiB. A high-only mapping blocks that test.

## Recovery

On **HOLD** or uncertain DMA completion, keep power connected and the
bench reserved. Do not unload the driver, reboot or reprogram until
retirement is confirmed. If clock restoration fails, keep the same design
loaded and preserve the reported `clock.dict` snapshot.

## Optional USB JTAG on AlmaLinux 9.8

On the USB host, build [openFPGALoader v0.13.1](https://github.com/trabucayre/openFPGALoader/tree/v0.13.1)
with [EPEL and CRB](https://wiki.almalinux.org/repos/Extras.html#epel).
These commands enable additional repositories. Run them outside the source tree.

```sh
sudo dnf install dnf-plugins-core epel-release
sudo dnf config-manager --set-enabled crb
sudo dnf install git cmake make gcc-c++ gzip pkgconf-pkg-config libftdi-devel libusbx-devel zlib-devel
git clone --depth 1 --branch v0.13.1 https://github.com/trabucayre/openFPGALoader.git
cmake -S openFPGALoader -B openFPGALoader/build -DENABLE_UDEV=OFF -DENABLE_CMSISDAP=OFF -DENABLE_LIBGPIOD=OFF
cmake --build openFPGALoader/build --parallel 2
install -Dm755 openFPGALoader/build/openFPGALoader "$HOME/.local/bin/openFPGALoader"
export PATH="$HOME/.local/bin:$PATH"
openFPGALoader -V
```

For group access, an administrator can create the `hawkeye` group, add
the operator and install this rule in `/etc/udev/rules.d/99-z-hawkeye.rules`.

```text
SUBSYSTEM=="usb", ATTR{idVendor}=="09fb", ATTR{idProduct}=="6001", MODE="0660", GROUP="hawkeye"
```

Reload with `sudo udevadm control --reload-rules`, reconnect the idle USB
cable and log in again. Verify `openFPGALoader -V` in the new shell before
retrying `python3 hawkeye.py` from `bringup/`.
