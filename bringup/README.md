# Check a used HawkEye-20G-480

Start with a JTAG check that preserves the running design. For a stronger test, load two known designs into volatile FPGA memory and check their responses. The [release kit](https://github.com/AEW2015/Arria10-HawkEye-20G-48/releases/tag/bringup-v1.0.0) includes both designs and runs without Quartus.

| Test | A pass tells you | Changes the FPGA design |
| --- | --- | --- |
| `python3 hawkeye.py` | One expected Arria 10 responds and shifts three data patterns correctly | No |
| `python3 hawkeye.py --load clock --replace-sram` | Configuration succeeded, the board clock drives logic, and the Si5338 answers two ID reads | Yes |
| `python3 hawkeye.py --load native --replace-sram` | Configuration succeeded and the PCIe monitor saw Gen3 ×8 in L0 on 30 of 30 samples | Yes |
| `python3 hawkeye.py --check-native` | The kit's native monitor is still responding and the link passes again | No |
| `python3 pcie.py --profile native` | Linux and live configuration agree on device identity and BAR0, with Gen3 ×8 at both ends | No |

**Scope.** These checks screen for common faults. They cannot authenticate a used card, establish the contents of its flash, or certify long-term reliability. DDR4, SFP+, flash, DMA, PCIe payload integrity and clock frequency accuracy remain untested. For those interfaces, start with the [reference projects and validation limits](https://github.com/AEW2015/Arria10-HawkEye-20G-48/tree/bringup-v1.0.0#run-the-tests).

## 1. Set up a test station

* Confirm **Gidel HawkEye-20G-480, PCB 5B23, Arria 10 GX 10AX048E4F29E3SG**. Check for damaged contacts, corrosion, loose parts and heatsink issues. A JTAG ID alone cannot confirm the board model or pinout. The [HawkEye family](https://gidel.com/product/low-power-accelerator-board/) includes other variants.
* Use a dedicated test host for a card of unknown provenance. An unknown design may start from flash at power-up. Check power and cooling requirements and connect the target with power off. Verify J1 orientation and cable voltage compatibility using the **Gidel HawkEye Data Book**, April 2021, Figure 5, p. 19. Use a slot wired for at least Gen3 ×8 for the PCIe test.
* On Linux, use Python 3.9 or newer and exactly one USB-Blaster I (`09fb:6001`). The tested [openFPGALoader](https://trabucayre.github.io/openFPGALoader/guide/install.html) is v0.13.1 with USB-Blaster support. On Debian/Ubuntu try `sudo apt install python3 openfpgaloader unzip`. Check `openFPGALoader -V` and `openFPGALoader --help` for `--misc-device`. Use the project's USB permissions instructions if the cable cannot open.
* Reserve the board and close other JTAG clients. The tool takes a nonblocking per-user lock at `~/.cache/quartus-jtag/arria10.lock` and respects `arria10.payload-hold` in the same directory. These only coordinate cooperating processes. Follow your lab's bench reservation procedure as well.

Download **hawkeye-bringup-v1.0.0.zip** and **SHA256SUMS** from the release. The automatic GitHub source archives omit the images. From the download directory run

```sh
sha256sum -c SHA256SUMS
unzip hawkeye-bringup-v1.0.0.zip
cd hawkeye-bringup-v1.0.0
sha256sum -c SHA256SUMS
python3 hawkeye.py
```

Expect `PASS  JTAG 0x02E240DD, capture-IR and 3 BYPASS patterns`. Stop here if you need to preserve the running design. The script verifies the full ID from the wire, checks the instruction capture bits, then compares two 32-bit and one 1024-bit BYPASS scans. It only resets the JTAG state machine. See the [Arria 10 JTAG instruction table](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/supported-jtag-instruction).

Alternatively, open **HawkEye.ipynb** in a local Jupyter environment beside the scripts. Its default **Run All** performs the JTAG check. Set the mode in the notebook to choose another test. The command-line tools need only the Python standard library.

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

The native scatter design comes from this repository. The check reads the monitor signature and requires `0x00007F0F` in 30 samples about 100 ms apart. This includes link up, reset released, LTSSM L0, Gen3 and eight lanes. The tool never starts its DMA engine.

On the **Linux PCIe host**, run

```sh
python3 pcie.py --profile native
```

If JTAG and PCIe are on different hosts, stream the script from the JTAG machine, replacing `PCIE_HOST` with your SSH destination.

```sh
ssh PCIE_HOST python3 - --profile native --json < pcie.py > host.json
```

The host check reads sysfs and the first 64 configuration bytes. It expects direct PCI addressing as on the tested x86 host. It never opens BAR memory, changes drivers, writes PCI settings, rescans or reboots. Use `lspci -Dnn` to find addresses if multiple cards match. Select one with `--bdf DDDD:BB:DD.F` and optionally require an immediate parent with `--upstream DDDD:BB:DD.F`.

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
| Native monitor fails | Check slot reference clock, reset, lane sharing and slot wiring. With the native kit image still loaded, repeat `python3 hawkeye.py --check-native`. |
| Link passes, host is missing or live BAR0 is zero | Linux can retain a stale allocation after reconfiguration. Do not access BAR memory. On an idle dedicated system, use its supported enumeration procedure or warm reboot with the FPGA powered. Then rerun `--check-native` and the host check. Address translation on other platforms can also cause a mismatch. |

Both scripts accept `--json`. Exit codes are **0** for the requested checks passing, **1** for a failed check and **2** for usage or environment errors. Host reports include Linux boot ID, driver binding, addresses and cumulative AER totals when available. Review before sharing. Run `python3 -B -m unittest discover -s .` from the kit directory for software tests without hardware.
