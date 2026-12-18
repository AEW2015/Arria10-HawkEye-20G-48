# Check a used HawkEye-20G-480

Start with a JTAG check that preserves the running design. For a stronger test, load two known designs into volatile FPGA memory and check their responses. The [release kit](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/tag/bringup-v1.3.0) includes both designs and runs without Quartus.

**Choose by where the card is plugged in.** In the split setup, the Pi runs USB JTAG and the AlmaLinux machine contains the card. Only the machine with the card runs the host check. The installed commands `hawkeye-check` and `hawkeye-pcie` accept the same options as `python3 hawkeye.py` and `python3 pcie.py` respectively.

| Test from the ZIP | A pass tells you | Changes the FPGA design |
| --- | --- | --- |
| `python3 hawkeye.py` | One expected Arria 10 responds and shifts three data patterns correctly | No |
| `python3 hawkeye.py --load clock --replace-sram` | Configuration succeeded, the board clock drives logic, and the Si5338 answers two ID reads | Yes |
| `python3 hawkeye.py --load native --replace-sram` | Configuration succeeded and the PCIe monitor saw a stable Gen3 ×1, ×2, ×4 or ×8 link in L0 on 30 of 30 samples | Yes |
| `python3 hawkeye.py --check-native` | The kit's native monitor is still responding and the link passes again | No |
| `python3 pcie.py --profile native` | Linux and live configuration agree on device identity and BAR0, with matching Gen3 width at both ends | No |

**Scope.** These checks screen for common faults. They cannot authenticate a used card, establish the contents of its flash, or certify long-term reliability. DDR4, SFP+, flash, DMA, PCIe payload integrity and clock frequency accuracy remain untested. For those interfaces, start with the [reference projects and validation limits](https://github.com/AEW2015/Arria10-HawkEye-20G-48/tree/bringup-v1.3.0#run-the-tests).

## 1. Set up a test station

* Confirm **Gidel HawkEye-20G-480, PCB 5B23, Arria 10 GX 10AX048E4F29E3SG**. Check for damaged contacts, corrosion, loose parts and heatsink issues. A JTAG ID alone cannot confirm the board model or pinout. The [HawkEye family](https://gidel.com/product/low-power-accelerator-board/) includes other variants.
* Use a dedicated test host for a card of unknown provenance. An unknown design may start from flash at power-up. Check power and cooling requirements and connect the target with power off. Verify J1 orientation and cable voltage compatibility using the **Gidel HawkEye Data Book**, April 2021, Figure 5, p. 19. Use a slot wired for at least Gen3 ×8 for the full PCIe test.
* Use Python 3.9 or newer. The JTAG station needs [openFPGALoader](https://trabucayre.github.io/openFPGALoader/guide/install.html) with USB-Blaster support, `--misc-device` and exactly one USB-Blaster I (`09fb:6001`). The PCIe host check works with Python alone.
* Reserve the board and close other JTAG clients. The tool takes a nonblocking per-user lock at `~/.cache/quartus-jtag/arria10.lock` and respects `arria10.payload-hold` in the same directory. These only coordinate cooperating processes. Follow your lab's bench reservation procedure as well.

Download the [release asset](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/tag/bringup-v1.3.0) for your OS and the accompanying **SHA256SUMS** into a new directory. Check the downloaded files with `sha256sum --ignore-missing -c SHA256SUMS` and confirm your file shows `OK`. The packages are unsigned. Each contains both images, the CLI, tests and notebook. Allow about 100 MiB for installation and another 50 MiB of temporary storage for a load.

### AlmaLinux 9.8 x86-64 on the farm

The RPM provides both commands. The PCIe host needs no USB cable, third-party repository, Quartus installation or driver for this test. With the native image running and the bench reserved, use

```sh
sudo dnf install ./hawkeye-bringup-1.3.0-1.el9.noarch.rpm
hawkeye-pcie --profile native
```

Use `--json` to save the result. The farm's actual devices can be selected explicitly with `--bdf` and `--upstream`. If installation is unavailable, use the ZIP or stream the host check over SSH as shown below. For a USB cable on AlmaLinux, see [optional loader setup](#optional-usb-jtag-on-almalinux-98).

### Raspberry Pi OS 13 Trixie, 32-bit or 64-bit

The same `all.deb` works with either user space. APT installs the ARM build of [openFPGALoader](https://packages.debian.org/trixie/openfpgaloader). Run the test as your normal user.

```sh
sudo apt update
sudo apt install ./hawkeye-bringup_1.3.0-1_all.deb openfpgaloader
openFPGALoader -V
hawkeye-check
```

For a permissions failure, check the packaged udev rules and `id -nG`. On a headless Pi with a `plugdev` rule, add the user to that group if needed with `sudo usermod -aG plugdev "$USER"`. Log out and back in, then reconnect the idle USB cable. Use a Pi with sufficient free RAM for large scans. The loader alone used about 260 MiB during a reference SRAM load.

### Portable ZIP on either system

The automatic GitHub source archives omit the images. With `unzip` and the dependencies for your role installed, run

```sh
unzip hawkeye-bringup-v1.3.0.zip
cd hawkeye-bringup-v1.3.0
sha256sum -c SHA256SUMS
# On the JTAG station
python3 hawkeye.py
# On the PCIe host, with the native image running
python3 pcie.py --profile native
```

On the JTAG station expect `PASS  JTAG 0x02E240DD, capture-IR and 3 BYPASS patterns`. Stop here if you need to preserve the running design. The script verifies the full ID from the wire, checks the instruction capture bits, then compares two 32-bit and one 1024-bit BYPASS scans. It only resets the JTAG state machine. See the [Arria 10 JTAG instruction table](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/supported-jtag-instruction).

### Read the saved results or check another card

[Open HawkEye.ipynb on GitHub](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/bringup-v1.3.0/bringup/HawkEye.ipynb) to read the recorded results without installing Jupyter. The standalone notebook includes the outputs and two plots. The charts distinguish timing budgets from physical windows and simulated PCIe rates from hardware measurements.

For local use, open a copy of the notebook beside the extracted scripts in Jupyter. If you installed the RPM or DEB, copy it from `/usr/share/hawkeye-bringup/` to a writable folder. The included outputs are visible without Matplotlib. Install Matplotlib 3.6 or newer in the kernel environment to regenerate the charts.

* **Part A, sections 1–11** explains the reference readings. The default `reference` mode keeps **Run All** offline.
* **Part B, sections 12–14** runs your chosen test. Set `mode` to `jtag` on the Pi or `pcie` on the farm. Both SRAM loads require explicit confirmation. Leave `link = "gen3"` for any supported Gen3 width.
* **Sections 15–16** can import a DDR4 stress log and a native scatter benchmark, then save your own JSON separately.
* **Part C, section 17** is optional. It contains the SFP+ reference run and a separate log import. You can skip it entirely.

The remaining commands use ZIP filenames. Substitute the installed commands as described above.

## 2. Exercise the FPGA and clock chip

**Each load erases the current SRAM configuration, interrupts PCIe, and leaves the selected image running.** Stop workloads, DMA and drivers on the target first. Have a known-good way to restore your board. Keep power and the cable connected throughout each load, which can take several minutes. The tool never programs flash or writes a clock profile. Power cycling can reload whatever image the seller left in flash.

```sh
python3 hawkeye.py --load clock --replace-sram
```

The first test leaves the FPGA without a PCIe endpoint. It checks programming status, JTAG USERCODE, the probe signature, and two successive reads of Si5338 register 2 at I²C address `0x71`. The completion flag must change on each read, with zero error and low six ID bits `0x26`. This exercises logic driven from AA16. It does not test PLL lock or measure the clock rate.

## 3. Check the slot and the PCIe host

With the root complex powered and out of reset, run on the JTAG machine

```sh
python3 hawkeye.py --load native --replace-sram
```

The native scatter design comes from this repository. The default `--link gen3` accepts **Gen3 ×1, ×2, ×4 and ×8**. The tool probes the width once and checks that exact monitor word in 30 samples about 100 ms apart. Each sample must show link up, reset released and LTSSM L0. A narrower link passes without a warning. The tool never starts its DMA engine.

On the **Linux PCIe host**, run

```sh
python3 pcie.py --profile native
```

If JTAG and PCIe are on different hosts, stream the script from the JTAG machine, replacing `PCIE_HOST` with your SSH destination.

```sh
ssh PCIE_HOST python3 - --profile native --json < pcie.py > host.json
```

### Link width and bandwidth

The host requires 8 GT/s and the same width at both ends by default. The JSON field `link_target` records the request and `link_actual` records the stable negotiated link. Only the active lanes are tested. To check a specific slot width, give both tools the same strict option, such as `--link gen3x4`. These options do not change PCIe settings.

| Gen3 width | Exact option | Native monitor word | Scatter target in GB/s |
| --- | --- | --- | ---: |
| ×1 | `gen3x1` | `0x00007E2F` | 0.787692 |
| ×2 | `gen3x2` | `0x00007E4F` | 1.575385 |
| ×4 | `gen3x4` | `0x00007E8F` | 3.150769 |
| ×8 | `gen3x8` | `0x00007F0F` | 6.301538 |

The [separate scatter benchmark](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/bringup-v1.3.0/pcie_native/README.md#scatter-dma-benchmark) uses 80% of the negotiated encoding ceiling for each of three trials. Those rates are targets. The kit's normal link and BAR checks do not measure bandwidth.

### Using the Pi as the PCIe host

Keep `gen3` when the card is plugged into the farm. If the card itself is on a [Pi 5 PCIe connector](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#raspberry-pi-connector-for-pcie), that connector defaults to **Gen2 ×1**. This requires a suitable powered PCIe adapter and support for the endpoint. Check the adapter and board power requirements separately. A USB-Blaster connection alone supplies no PCIe link. The direct Pi configuration has been tested in software only.

Select the same target on both ends. The first command replaces the SRAM design. For an existing kit image use `--check-native --link gen2x1` instead.

```sh
hawkeye-check --load native --replace-sram --link gen2x1
hawkeye-pcie --profile native --link gen2x1
```

For a single-lane host already configured for 8 GT/s, the default `gen3` accepts ×1. A one-lane pass leaves seven lanes untested.

### Host results

The host check reads sysfs and the first 64 configuration bytes for both the endpoint and its upstream bridge. It uses the bridge windows to translate Linux CPU addresses into PCI bus addresses before comparing BARs. It never opens BAR memory, changes drivers, writes PCI settings, rescans or reboots. Use `lspci -Dnn` to find addresses if multiple cards match. Select one with `--bdf DDDD:BB:DD.F` and optionally require an immediate parent with `--upstream DDDD:BB:DD.F`.

| Host profile | PCI ID | Required memory BARs |
| --- | --- | --- |
| `native` | `1172:a149` | BAR0, 4 KiB |
| `pio` | `1172:a148` | BAR2, 4 KiB |
| `dma` | `1172:e001` | BAR0, 512 bytes and BAR4, 32 KiB |

Omitting `--profile` selects a single matching function. The last two profiles support the repository's separately built examples. PCI IDs can be shared by several designs. Verify the image independently before using a driver or attempting transfers.

## How to interpret a failure

| Observation | What to check next |
| --- | --- |
| Cable missing, busy, or multiple matches | Check USB permissions, other JTAG clients, and the number of connected USB-Blaster I cables. Wait for the current test to finish. |
| Wrong ID or unstable BYPASS | Stop before loading. Check the PCB and chip markings, power, J1 orientation and cable integrity on a known-good setup. |
| Missing image or checksum mismatch | Extract a fresh copy of the release kit. Each load requires the exact SHA-256 embedded in `hawkeye.py`. |
| Timeout or TDO mismatch during a load | SRAM may already have changed. Keep the host idle. Check power, cable, board revision and the reported stage before restoring a known design. |
| Si5338 check fails after successful configuration | Check the 125 MHz source and the H20/H21 I²C path. The kit targets the 5B23 device at `0x71`. |
| Native monitor fails | Check slot reference clock, reset, lane sharing, slot wiring and the selected link target. With the native kit image still loaded, repeat `python3 hawkeye.py --check-native` with the same `--link` setting. |
| Link passes, host is missing or live BAR0 is zero | Linux can retain a stale allocation after reconfiguration. Do not access BAR memory. On an idle dedicated system, use its supported enumeration procedure or warm reboot with the FPGA powered. Then rerun `--check-native` and the host check. If bridge data is missing, confirm that the host exposes the Type 1 configuration and resource windows. |

Both scripts accept `--json`. Exit codes are **0** for the requested checks passing, **1** for a failed check and **2** for usage or environment errors. Host reports include Linux boot ID, driver binding, addresses and cumulative AER totals when available. Review before sharing. Run `python3 -B -m unittest discover -s .` from the kit directory for software tests without hardware.

## Optional USB JTAG on AlmaLinux 9.8

Skip this section when a Pi runs JTAG. To use a USB-Blaster I on an AlmaLinux machine, build [openFPGALoader v0.13.1](https://github.com/trabucayre/openFPGALoader/tree/v0.13.1) with [EPEL and CRB](https://wiki.almalinux.org/repos/Extras.html#epel). This enables extra repositories on that machine.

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

Make the USB device accessible to the test operator through your local udev policy. For example, an administrator can assign only the USB-Blaster I to a dedicated group with this rule in `/etc/udev/rules.d/99-z-hawkeye.rules`.

```text
SUBSYSTEM=="usb", ATTR{idVendor}=="09fb", ATTR{idProduct}=="6001", MODE="0660", GROUP="hawkeye"
```

Create the group if necessary, add the operator and reload the rules with `sudo udevadm control --reload-rules`. Reconnect the idle USB cable and log in again before running `hawkeye-check`.

## Optional SFP+ loopback

The final notebook section shows the separate dual-cage reference results. To import your own capture, run the [loopback procedure](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/bringup-v1.3.0/sfp_fabric_probe/README.md) with two electrical loopbacks and set `sfp_log` in section 17. Leave it unset to skip this check. No earlier check depends on SFP+ hardware or logs.
