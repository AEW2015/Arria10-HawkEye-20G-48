# Check a used HawkEye-20G-480

[Download the v1.4.0 kit](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/tag/bringup-v1.4.0) · [View the notebook](HawkEye.ipynb) · [Validation and limits](VALIDATION.md)

**Reserve the bench, then start with `hawkeye-check`** or `python3 hawkeye.py` from the ZIP. This checks the JTAG chain while preserving the running FPGA design. Stop here if you need to keep its contents.

**Use [Run All](#run-all-in-jupyter) on an idle test bench** for clocks, memory, PCIe and optional SFP+ checks. The notebook verifies ten programming files and runs the supported tests after one confirmation. The checks can help you spot a faulty card. They cannot authenticate its origin, establish what is in flash or guarantee long-term reliability.

## Set up the bench

* Confirm **Gidel HawkEye-20G-480, PCB 5B23, Arria 10 GX `10AX048E4F29E3SG`** from the markings. The [HawkEye family](https://gidel.com/product/low-power-accelerator-board/) includes other variants with different pinouts. Check contacts, heatsink, cooling and power. Verify J1 orientation and cable voltage using the **Gidel HawkEye Data Book**, April 2021, Figure 5, p. 19.
* Use a dedicated test host. A used board can boot an unknown design from flash. Connect it with power off. Use a slot wired for Gen3 ×8 to test every lane. For DDR, check the SO-DIMM against the reference geometry below.
* Reserve the card, USB cable and PCIe host together. Close other JTAG clients. The scripts use a per-user lock at `~/.cache/quartus-jtag/arria10.lock` and respect `arria10.payload-hold` beside it. The lock covers individual operations by cooperating processes. Keep the bench reserved for the whole session.

| Role | Where to run it | Requirements |
| --- | --- | --- |
| JTAG and notebook | Linux machine with the USB cable | Python 3.9+, [openFPGALoader](https://trabucayre.github.io/openFPGALoader/guide/install.html) with `--misc-device` and exactly one USB-Blaster I (`09fb:6001`). Jupyter is optional for CLI use. |
| All eight SOFs | JTAG station with Quartus | Arria 10 support, `jtagconfig`, `quartus_pgm` and `quartus_stp` on the kernel's PATH. The kit uses prebuilt designs. |
| PCIe host | Linux computer containing the card | Python 3.9+ for enumeration. A sudo-capable operator and the [transfer prerequisites](#host-transfers) for active checks. |

On a split bench the Pi can run JTAG while the AlmaLinux farm host holds the card. The Pi can run the JTAG check and both SVF designs with openFPGALoader alone. For the full sequence, connect the USB cable to a Quartus-capable workstation. The notebook lists missing tools and skips the affected designs.

## Install one package

Download the matching release asset and **SHA256SUMS** into a fresh folder. Run `sha256sum --ignore-missing -c SHA256SUMS` and check that your package shows `OK`. The packages are unsigned. Each contains the scripts, notebook, tests, reference captures and ten files under `images/`. Allow about 250 MiB installed and at least 50 MiB of temporary storage per load. GitHub's automatic source archives omit the programming files.

The RPM and DEB install `hawkeye-check`, `hawkeye-pcie` and `hawkeye-host-test` under `/usr/bin/`. The notebook, images, optional driver **source** and test scripts are under `/usr/share/hawkeye-bringup/`. Both packages require Python 3.9 or newer. The DEB recommends openFPGALoader. Neither package sets up Jupyter, installs Quartus, compiles or inserts kernel modules, grants sudo privileges or changes PCIe boot settings.

### AlmaLinux 9.8 x86-64 on the farm

```sh
sudo dnf install ./hawkeye-bringup-1.4.0-1.el9.noarch.rpm
hawkeye-pcie --json
```

The host check reads PCI configuration and needs no USB cable or Quartus. For JTAG on AlmaLinux see [optional loader setup](#optional-usb-jtag-on-almalinux-98).

### Raspberry Pi OS 13 Trixie, 32-bit or 64-bit

```sh
sudo apt update
sudo apt install ./hawkeye-bringup_1.4.0-1_all.deb openfpgaloader
openFPGALoader -V
hawkeye-check
```

APT selects the ARM build of [openFPGALoader](https://packages.debian.org/trixie/openfpgaloader). Run diagnostics as your normal user. For USB access errors check the installed udev rules and `id -nG`. If a rule requires `plugdev`, use `sudo usermod -aG plugdev "$USER"`, log in again and reconnect the idle cable. Leave room for the kernel and loader in RAM. An earlier SVF load used about 260 MiB for the loader alone.

### Portable ZIP

```sh
unzip hawkeye-bringup-v1.4.0.zip
cd hawkeye-bringup-v1.4.0
sha256sum -c SHA256SUMS
python3 hawkeye.py
```

The first check expects one `0x02E240DD` device, instruction capture bits `01` and BYPASS scans of 32, 32 and 1,024 bits. It resets the JTAG state machine and leaves FPGA SRAM alone. See the [Arria 10 JTAG instructions](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/supported-jtag-instruction).

## Run All in Jupyter

**Programming replaces FPGA SRAM, interrupts PCIe and can overwrite both DDR banks.** Stop workloads, DMA and drivers on the target first. Verify that PCI bus mastering is off. Have a known recovery path. The kit leaves flash untouched. The final native design cannot recover the previous contents of SRAM or DDR.

1. Open a writable copy of `HawkEye.ipynb` in regular JupyterLab or Jupyter Notebook. Use your **normal account**, including for the kernel. Leave the copy next to the extracted ZIP scripts. For the RPM or DEB, copy the notebook from `/usr/share/hawkeye-bringup/` into your working folder. Run the kernel on the JTAG station. Matplotlib 3.6+ is optional for charts.
2. In the first code cell choose `host = "local"` for the same machine or set the SSH alias of the PCIe host. Remote checks use noninteractive SSH, so verify the host key and login first. For multiple cards set `bdf` and `upstream` to the endpoint and immediate bridge in lowercase `dddd:bb:dd.f` format. Use `lspci -Dnn` and `lspci -Dtv` on the host to find them. Leave `link = "gen3"` for any supported width or [require a width](#link-width-and-bandwidth).
3. Keep `overclock = False` and `loopbacks = False` for the standard sequence. Enable **2400T** only if you accept the experimental memory overclock. Enable **SFP+** only with electrical loopbacks installed in **both J17 and J18**. Set `offline = True` to inspect the kit without device access.
4. For optional **trusted-card DMA**, set `trusted_farm = True` or `pi_dma = True` in the first cell after reading the corresponding procedure below. Use at most one. Otherwise leave both off.
5. Choose **Restart Kernel and Run All**. Check the inventory, initial PCIe state and JTAG results. Type **`5B23`** only when you confirm the correct idle board, memory geometry and selected operations. An empty answer cancels before programming. Keep the kernel, cable and power connected. Each load can take several minutes.
6. **Save** the notebook. Review each device result, the corresponding host result and final recovery separately. Section 16 embeds the run in output metadata under `hawkeye`. Clearing outputs removes that record. Set `save_as` there to a new filename for a separate JSON export.

For a JSON checkpoint during programming, set `HAWKEYE_LOG` to a fresh writable file path in the kernel environment before starting. Each checkpoint replaces that file. Keep the original notebook if you want to preserve its saved outputs.

### What the ten files exercise

An inventory **PASS** checks file bytes only. The kit verifies the pinned SHA-256 again at load time. All loads start with openFPGALoader JTAG checks. Quartus Programmer loads the SOFs. The two SVFs let openFPGALoader load the same clock and scatter designs without Quartus.

| File under `images/` | Device check | Host transfer when available |
| --- | --- | --- |
| `clock.sof`, `clock.svf` | USERCODE and signature, then two fresh reads of Si5338 register 2 at I²C `0x71`. Low six ID bits must equal `0x26`. | No PCIe endpoint |
| `ddr1600.sof` | DDR4-1600 training and four full passes over each bank | — |
| `ddr2400t.sof` | Optional DDR4-2400T stress. Exceeds the onboard rating and has negative modeled timing margins. | — |
| `pcie-pio.sof` | 30 stable L0 link samples | BAR2 scratch reads, writes and restoration |
| `pcie-dma.sof` | 30 stable L0 link samples | Integrated DMA, three 16 MiB trials per direction for H2C, C2H and simultaneous transfers |
| `pcie-native.sof` | 30 stable L0 samples with link up and reset released | Native DMA smoke test, one 32-bit word each way |
| `native.svf`, `native.sof` | USERCODE, signature and 30 stable L0 samples | Native scatter benchmark, three 96 MiB card-to-host trials |
| `sfp.sof` | Optional W24 reference within 1% of 156.25 MHz, 50/50 good sample pairs and zero first-error captures | — |

**DDR4** requires onboard Bank A (1 GiB ×32) and the reference Bank B SO-DIMM (4 GiB ×64, single-rank non-ECC with ×16 components). Check the module SPD. Four passes total 4,096 and 16,384 MiB verified respectively. Those counters measure coverage. The clock probe alone does not measure frequency or verify PLL lock.

**DDR and SFP+** temporarily change Si5338 settings. The helper saves the affected registers and checks their restoration by readback. The SFP+ test loads the image again with the reference clock running for calibration. Electrical loopback exercises the local paths only.

**Final load** normally selects the native scatter design via `native.sof` or falls back to `native.svf` when the Quartus programming tools are unavailable. Device failures stop the sequence and the runner attempts this final load when cleanup permits. A final PASS covers the native check only. See [recovery](#recovery) for HOLD or an interrupted run.

## Run one check from the command line

Run these examples from the ZIP directory or `/usr/share/hawkeye-bringup/`. The installed commands `hawkeye-check`, `hawkeye-pcie` and `hawkeye-host-test` correspond to `hawkeye.py`, `pcie.py` and `host_test.py`. Add `--json` for machine-readable results.

| Goal | Command |
| --- | --- |
| Preserve the current design | `python3 hawkeye.py` |
| Recheck the running native scatter monitor | `python3 hawkeye.py --check-native` |
| Read Linux PCIe state | `python3 pcie.py --profile native` |
| Read a remote host from the ZIP | `ssh PCIE_HOST python3 - --profile native --json < pcie.py > host.json` |

**Each command below replaces SRAM and leaves its chosen design running.** Pick one for the intended test. The DDR commands destroy both banks' contents.

| Test | Command |
| --- | --- |
| Clock probe with openFPGALoader | `python3 hawkeye.py --load clock --replace-sram` |
| Scatter monitor with Quartus | `python3 hawkeye.py --load native --format sof --replace-sram` |
| DDR4-1600 | `python3 ddr_test.py --rate 1600 --replace-sram --overwrite-ddr` |
| Experimental DDR4-2400T | `python3 ddr_test.py --rate 2400t --replace-sram --overwrite-ddr --allow-overclock` |
| PIO link | `python3 interfaces.py pcie-pio --replace-sram` |
| Integrated DMA link | `python3 interfaces.py pcie-dma --replace-sram` |
| Native smoke link | `python3 interfaces.py pcie-native --replace-sram` |
| Dual electrical loopback | `python3 interfaces.py sfp --replace-sram` |

Both `--load` profiles default to `--format svf`. Use `--format sof` for Quartus. These JTAG commands leave host transfers to a separate step. The notebook uses `run_all.py` to coordinate the commands.

### Host transfers

The read-only `pcie.py` checks Linux and live PCI identity, link speed and width at both ends, and memory BAR assignments through the upstream bridge. It never opens BAR memory. Select one endpoint with `--bdf` and its bridge with `--upstream` when necessary.

| Loaded design | `pcie.py --profile` | PCI ID and memory BARs | `hawkeye-host-test` profile |
| --- | --- | --- | --- |
| BAR2 PIO | `pio` | `1172:a148`, BAR2 4 KiB | `pcie-pio` |
| Integrated DMA | `dma` | `1172:e001`, BAR0 512 B and BAR4 32 KiB | `pcie-dma` |
| Native smoke | `native` | `1172:a149`, BAR0 4 KiB | `pcie-native` |
| Native scatter | `native` | `1172:a149`, BAR0 4 KiB | `native` |

`hawkeye-host-test PROFILE` checks enumeration by default. Add `--transfer` only for an exclusively reserved, freshly loaded matching design. The native images share a PCI ID. Confirm which file you loaded. For example, on the host with the PIO design active, substitute your actual addresses in this command.

```sh
hawkeye-host-test pcie-pio --bdf 0000:02:00.0 --upstream 0000:00:01.1 --transfer --json
```

* **PIO** requires an idle, unbound endpoint. `pio.py` checks four BAR2 words with complementary patterns in two sweeps, restores the words and verifies the original PCI command flags. Run All tries normal user access first. **Only if PIO access is denied** does it try `sudo -n /usr/bin/hawkeye-host-test` on the PCIe host with the selected profile and addresses. Install the RPM or DEB there for this fallback. It requires existing noninteractive sudo authorization. Keep the notebook and kernel under your normal account.
* **Standard VFIO DMA** requires a hardware IOMMU, VFIO Type 1, an isolated group accessible to the operator, the endpoint bound to `vfio-pci`, sufficient locked memory, a C compiler and Linux VFIO headers. The host compiles the included `dma_smoke.c` and runs it as the user. The [scatter benchmark](https://github.com/AEW2015/Arria10-HawkEye-20G-48/blob/bringup-v1.4.0/pcie_native/README.md#scatter-dma-benchmark) requires Gen3 and at least 5 MiB of locked memory.
* **Standard Run All** pins the endpoint and bridge before programming. This first pass leaves drivers and bus enumeration alone. An unbound host can pass the link check and report DMA **BLOCKED**. To test DMA separately, finish programming first, use the host's normal VFIO setup for that exact endpoint and run the matching host command with `--transfer`. Release the driver before any further programming.

### Link width and bandwidth

The default `--link gen3` accepts 8 GT/s at ×1, ×2, ×4 or ×8. Only active lanes are tested. To require a particular width, give the same option to both JTAG and host checks. The benchmark targets below are 80% of the negotiated Gen3 encoding ceiling for each of three trials. A link check alone cannot establish bandwidth.

| Width | Exact option | Native monitor word | Scatter target in GB/s |
| --- | --- | --- | ---: |
| ×1 | `gen3x1` | `0x00007E2F` | 0.787692 |
| ×2 | `gen3x2` | `0x00007E4F` | 1.575385 |
| ×4 | `gen3x4` | `0x00007E8F` | 3.150769 |
| ×8 | `gen3x8` | `0x00007F0F` | 6.301538 |

For a card attached directly to a [Pi 5 PCIe connector](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#raspberry-pi-connector-for-pcie) at 5 GT/s ×1, use a suitable powered adapter and `--link gen2x1` at both ends. This configuration has software-only coverage. A Pi connected by USB alone supplies no PCIe link. Keep the farm slot's target when the card is in the farm.

## Attended Farm benchmark

**Use only the trusted lab card.** The optional `farm_benchmark.py` pass is specific to the dedicated Linux x86-64 test port `0000:00:01.1` (`8086:1905`), one endpoint `0000:02:00.0` and Gen3 ×8. Do not run kernel DMA on unknown hardware. The reference Farm has no hardware IOMMU isolation. A faulty or malicious endpoint could overwrite host memory. The tool never enables VFIO's unsafe mode.

The [driver sources](farm_dma/) use the Linux DMA API and perform bounded operations on coherent buffers. The native driver verifies a 32-bit round trip and, for scatter, three 96 MiB card-to-host trials. The vendor driver compares every word over 1,024 batches of eight 2 KiB descriptors per trial. It times host-to-card, card-to-host and simultaneous traffic separately. Each phase runs three times. The report distinguishes transfer time from elapsed wall time with preparation and verification. Duplex totals include both directions.

1. Reserve the card, JTAG and the dedicated PCIe bus. Start with the verified native scatter monitor, an unbound and disabled function, a 4 KiB BAR0 allocated by Linux and an initial live BAR0 of zero. This is the recorded Farm baseline. The operator needs interactive sudo, SSH login, `make`, GCC, kmod, a matching `kernel-devel` tree and a host that allows these modules. On AlmaLinux the one-time dependency command is `sudo dnf install make gcc kmod kernel-devel-$(uname -r)`. Do not disable a module signing policy to run a test.
2. In the first cell set `host` to the Farm SSH alias and `trusted_farm = True`. Use Run All, type `5B23` at the board prompt and `FARM 5B23` at the driver prompt in section 13. Python builds the two drivers and a BAR allocation helper under your login account. The notebook displays one temporary Python command for a terminal logged into that same Farm account. Check the source and the digest before continuing.
3. Paste that line once into your Farm terminal within 10 minutes. The launcher checks the bundle before invoking sudo. Enter any password **there only**. Wait for `finished RESTORED` and verify the final status in the notebook. The helper verifies the bundle digest, kernel, boot, topology, operator session and device state. The workstation verifies and reloads each pinned image before the corresponding action. The host temporarily maps only the Linux-assigned native BAR. It removes the idle endpoint between designs and rescans just that secondary bus. The two class-zero designs can return without assigned BARs after a rescan. If all expected windows are empty, a temporary [allocation helper](farm_dma/windows/) uses Linux `pci_assign_resource` on that idle endpoint. It has no address arguments and cannot enable DMA. The notebook verifies the live BARs before any transfer. Removing the test function releases its assignments. No reboot, persistent driver installation or change to sudoers is part of the procedure.
4. Check data integrity, per-trial speed, the scatter target, module removal and the final restored baseline individually. A missed performance target can coexist with correct data. A missing completion leaves the affected driver and allocations held. Stop and follow [Recovery](#recovery) if the result is **HOLD**.

## Raspberry Pi DMA

This setup assumes **Pi 5 with Gen3 ×1 already active** and the card in a powered PCIe slot attached to the Pi. The commands preserve the boot and link configuration. Use 64-bit Trixie with a matching 64-bit kernel and headers, `make`, GCC, `kmod` and a normal user with sudo access. The optional drivers live in [pi_dma](pi_dma/) and share test code with [farm_dma](farm_dma/). Kernel builds use the running kernel’s headers. The RPM and DEB never insert modules during installation.

**Only on a trusted, freshly programmed test card**, identify the matching function and immediate Broadcom upstream bridge with `hawkeye-pcie --link gen3x1 --json`. Use the reported addresses. The examples below assume the indicated addresses. For automatic capture, run the notebook kernel and USB-Blaster on the Pi. Choose `host = "local"` and `pi_dma = True` in the first cell. Run All loads the native scatter image and displays a command to paste into a Pi terminal. If a separate computer runs JTAG, use the Pi terminal commands below after programming and import the JSON with `pi_import` in section 13. For direct use run the matching command from a writable directory. For the ZIP, replace the installed path with the path to the extracted script.

```sh
python3 /usr/share/hawkeye-bringup/pi_benchmark.py native.svf --bdf 0001:01:00.0 --upstream 0001:00:00.0 --transfer --output pi-scatter.json
```

Load and enumerate `pcie-dma.sof` separately using a Quartus-capable station for the integrated engine. Check the live and cached `1172:e001` identity, BAR0 and BAR4 before running the second command. The integrated design has a 32-bit completion path. The driver requires coherent DMA bus addresses below 4 GiB. A high-only mapping stops the test before DMA. The native design supports 64-bit addresses. Use a writable output directory.

```sh
python3 /usr/share/hawkeye-bringup/pi_benchmark.py pcie-dma.sof --bdf 0001:01:00.0 --upstream 0001:00:00.0 --transfer --output pi-vendor.json
```

Omit `--transfer` for preflight. The helper requires the trusted image name, explicit slot and terminal confirmation. It builds in a private directory, asks sudo to load the selected driver, records the trial data and verifies cleanup. Import a saved result with `pi_import`. A Gen3 ×1 scatter trial must complete within **127,795,200 ns** to meet 80% of the encoded ceiling, about **0.787692 GB/s**. A Pi with a PCI-disabled kernel can still run USB JTAG. See the [target verification](VALIDATION.md).

## Recovery

| Observation | Next step |
| --- | --- |
| Cable missing, busy or ambiguous | Check USB permissions, bench ownership, other JTAG clients and the count of USB-Blaster I cables. Quartus and openFPGALoader must see the same cable and single TAP. |
| Wrong ID or unstable BYPASS | Stop before programming. Check PCB and chip markings, power, J1 orientation and cable integrity. |
| Missing file or digest mismatch | Extract a fresh complete kit. Run All checks all ten files, including optional cases. |
| Load timeout or TDO mismatch | Assume SRAM may have changed. Keep the host idle. Check cable, power and the failing stage before attempting recovery. |
| Clock probe fails | Check the AA16 source and H20/H21 I²C path to the 5B23 Si5338 at `0x71`. |
| Native monitor fails | Check slot reference clock, reset, lane sharing, slot wiring and required width. Repeat `hawkeye-check --check-native` if the scatter design remains loaded. |
| Link passes but host identity or BARs differ | Keep BAR and DMA access stopped. Linux can retain stale resources across loads. On a dedicated idle host use its supported enumeration procedure or a warm reboot with the FPGA powered. Recheck the monitor and host before transfers. |
| Transfer **BLOCKED** or **NOT_RUN** | Read the reported reason. Check slot selection, assignment and permissions. No transfer pass was established. |
| **HOLD**, failed restoration or interrupted test | Keep power connected and the bench reserved. Stop further loads. Check Si5338 restoration, PCI command flags, driver state and DMA cleanup before reuse. |

If clock recovery is unconfirmed, preserve the reported private `clock.dict` file. **Keep the matching DDR or SFP+ image loaded.** With the original card and cable exclusively held, the helper can retry restoration using that run's exact profile (`ddr1600`, `ddr2400t` or `sfp`) and snapshot. For example, from the kit directory for a DDR4-1600 failure, substitute the actual snapshot path.

```sh
quartus_stp -t clock_profile.tcl restore ddr1600 /path/from/report/clock.dict
```

Require `SI5338_ORIGINAL_PROFILE_RESTORED` and zero Quartus errors. If the snapshot or matching design is missing, use the lab's known-good clock recovery procedure. Once the clocks and host are safe, `hawkeye-check --load native --replace-sram` loads the kit's native scatter image. Power cycling may reload whatever the seller left in flash.

## Logs and software checks

The optional offline readers accept one complete text capture each. Use `ddr_log.parse` for `read_memory_stress.tcl`, `sfp_log.parse` for `read_status.tcl` and `scatter_log.parse` for `dma_smoke --sg-write`. For example, from the kit directory in Python or Jupyter run

```python
from pathlib import Path
import ddr_log

print(ddr_log.parse(Path("captures/ddr1600.txt").read_text()))
```

The bundled captures are earlier reference data. A file cannot prove which board produced it. Review saved JSON for device addresses, boot IDs and cumulative error counters before sharing. Run `python3 -B -m unittest discover -s .` in the kit directory for offline software tests. Maintainers can find `prepare_images.py` and `package.py` in the source repository. See [validation and packaging](VALIDATION.md).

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
