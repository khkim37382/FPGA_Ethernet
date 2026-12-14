# DE10 setup notes and lessons — 2026-11-16

**Verified:** the DE10-Standard boots Linux, accepts SSH over Ethernet, and runs
our freshly cross-built ARM sender. The Mac received and decoded its five
simulated records with an exact byte match.

**Still outstanding:** Quartus build/fitting/timing, custom N3 HPS handoff and
UIO integration, physical N3 acquisition, and sustained-load testing. No N3
daughtercard was attached. This was an HPS/network smoke test, not an FPGA/DUT
acquisition test. Windows/Linux host operation is documented but has not been
physically tested in this session.

## What we learned

| Observation | Resolution / reusable lesson |
|---|---|
| The old 4 GB card had boot files but no Linux root partition. | Inspect partition layout before assuming an SD card boots Linux. Use an exact-board official whole-card image when reimaging is justified. |
| macOS administrator authentication still produced EPERM on the raw SD device. | Root access and macOS privacy access are distinct. Prepare the operation and use an authorized Terminal; do not repeatedly change tools to evade the denial. |
| The stock image did not give eth0 an IP address. | For a headless direct link, provision static addressing and SSH before first boot. A cable alone supplies no DHCP service. |
| Ethernet showed 1 Gbit/s before we could log in. | Carrier, IP, ping, TCP, SSH and application data are separate verification stages. |
| The UART device did not enumerate on the Mac. | Check power, correct port, USB data cable and accessory permissions; do not assume a driver is the cause. UART is optional when Ethernet-only access can be provisioned. |
| The first SSH greeting timed out, but a longer bounded retry worked. | Allow first-boot initialization time. Host-key generation is a plausible explanation here, not a confirmed root cause. |
| The FPGA build tools were unavailable natively on macOS. | Do local HDL/software validation on the Mac and compile/program the FPGA through a supported Quartus host. |
| The HPS ARM executable worked even though the host was Apple Silicon. | Keep host and board architectures distinct. The receiver runs on the laptop; the ARM Linux sender runs on the DE10. |
| Five records arrived exactly over the physical link. | Record the tested payload/count and scope. This proves the HPS-to-Mac path for this smoke test, not UIO or real N3 acquisition. |

## Verified direct-link settings

| Item | Value in this run |
|---|---|
| Laptop Ethernet | 192.168.50.1/24 |
| DE10 HPS eth0 | 192.168.50.2/24 |
| Link | 1000baseT full duplex |
| SSH | root with a dedicated ECDSA client key; password login disabled |
| Board OS | Linux 4.5.0-00200-g1ec9f95, ARMv7 |
| Receiver | UDP 5000; standard-library Python 3.10+ |
| Test payload | 5 simulated records, 140 bytes, 1 datagram |
| Result | exact payload match, correct source IP, no sequence gaps in this run |

The example addresses are a local convention, not firmware or FPGA constants.
The [direct-link receiver config](../N3-Codes-Ethernet/ethernet/multi_fpga_receiver/config/direct_link_192_168_50.json)
is separate from the original 192.168.1.x twelve-board configuration.

See the [DE10 reference](../skills/fpga-board-setup/references/de10-standard.md)
for the inspected image details, static-network file, SSH provisioning and
bounded first-boot troubleshooting. The [portable evidence report](evidence/de10_hps_ethernet_2026-11-16.json)
contains the observed smoke-test counts and binary hashes without machine paths
or SSH credentials.

## Windows host run — 2026-12-07

**Verified on Windows 11 x64 (USB Realtek GbE adapter):** link, ping, SSH,
and Stage A replay. Five simulated records/140 bytes in one datagram matched
exactly from 192.168.50.2, sequence 0, no gaps, decoded as indices 0..4 /
counts 10..14. A 5 s unthrottled stream from the board's generic
`udp_stream_sender` delivered 53,659 of 53,839 datagrams (about 123 Mbit/s,
0.33% loss). This is still a CPU-to-host transport test, not FPGA/DUT acquisition.

| Observation | Resolution / reusable lesson |
|---|---|
| Receiver failed with `WinError 10013` on UDP 5000, then 5001. | NI Domain Service (`nidmsrv`) and NI Time Synchronization (`lktsrv`) hold them. The Windows guide uses UDP 5005 and [`direct_link_192_168_50_udp5005.json`](../N3-Codes-Ethernet/ethernet/multi_fpga_receiver/config/direct_link_192_168_50_udp5005.json). Change the firewall rule, receiver config and sender `--port` together; don't stop other services. |
| `New-NetIPAddress` reported "The object already exists". | 192.168.50.1 remained on an unplugged onboard NIC from an earlier setup. Windows rejects one IPv4 address on two adapters; back up and move it. |
| SSH logged in as root with no key or password. | The card was the stock Terasic Angstrom image with static eth0, not the prepared key-only card: no `n3-tools`, no `/dev/uio*`, no N3 `.rbf`. Keep it on the isolated link only. Stage A works after copying the sender with `scp -O`; live acquisition needs Stage B/C. |
| FPGA manager reported `operating` with all four HPS bridges enabled. | Configured fabric is not evidence that the N3 design is loaded. Confirm the bitstream source and the bridge ID through UIO. |

## Move the board to Windows or Linux

For the full copy-and-paste Windows procedure without Codex, use the
[Windows README](../README_WINDOWS.md), including the one-time new-key
bootstrap through the trusted Mac or UART.

Yes: keep the same DE10 SD card and ARM sender. Changing the host OS does not
require recompiling the FPGA design or converting the ARM executable into a
Windows/Linux host binary. The new host runs the Python receiver/decoder.

1. Generate a dedicated client key on the new host and authorize its **public**
   key through the still-working trusted Mac connection before moving the board.
   Keep the board host-key verification information. Private keys are not in Git.
2. Configure the new wired NIC as 192.168.50.1/24 if retaining the board's
   192.168.50.2 address. Avoid duplicate host IPs. Keep Wi-Fi/default routes intact.
3. Install Python 3.10+ and an SSH client; allow incoming UDP 5000 (5005 on
   Windows hosts where NI services hold 5000/5001) for the
   acquisition interface. No extra Python packages are needed for this receiver.
4. Use the direct-link config and a new log directory. On Linux use `python3`;
   on Windows use the installed launcher, commonly `py -3`.
5. Start the sender through SSH with `--dest` set to the new host's actual IP.
   Check exact fixture bytes before proceeding to real acquisition.

Host-specific procedures:
[macOS](../skills/fpga-board-setup/references/macos.md),
[Windows](../skills/fpga-board-setup/references/windows.md),
[Linux](../skills/fpga-board-setup/references/linux.md).

For FPGA generation/programming, check the exact Quartus version's
[official OS support matrix](https://www.altera.com/developers/software/os-support).
The project currently specifies Quartus 23.1 with Cyclone V support; Quartus
Lite 19.1 has also built Athena LSB (see "Quartus 19.1 build" below). Native
Windows/Linux hardware and drivers still need their own setup; Windows on ARM
or an arbitrary Linux architecture is not automatically supported.

## Reusable setup skill

The versioned [fpga-board-setup skill](../skills/fpga-board-setup/SKILL.md)
starts by identifying and announcing the laptop OS/architecture, then selects
its macOS, Windows or Linux setup section. Board-specific details are separate
so these DE10 lessons do not become incorrect defaults for another FPGA.

The skill is also installed locally under `~/.codex/skills/fpga-board-setup`.
On another machine, install/copy the entire `skills/fpga-board-setup` directory
into that machine's Codex skills directory. Invoke it as `$fpga-board-setup`.
Add future observed lessons to the relevant OS/board reference and distinguish
verification from inference. Publishing subsequent updates requires authorization.

SD backups/images, private keys, known_hosts snapshots and the original
machine-specific raw-write scripts stay local. Those scripts contain target
identities and host paths that must not become generic flashing instructions.

## Second board from a cloned card — 2026-12-07

Board 1's Linux card was imaged on Windows (built-in reader, raw read of the
partitioned first 1.6 GB) and written to a second card, verified by SHA-256.
Board 2 then booted, was moved to 192.168.50.3 by editing
`/etc/systemd/network/10-eth0.network`, and passed the replay as `--id 2`.

| Observation | Resolution / reusable lesson |
|---|---|
| One 1 MiB block failed to write: it lay inside the old card's still-mounted FAT32 volume. | Dismount the target's volumes before a raw write, and always read back and compare. Rewriting the block fixed it. |
| Both cards report serial `000000001539`. | That's the USB reader's serial, not the card's. Identify a card by partition layout and contents before writing. |
| After editing the address and restarting `systemd-networkd`, the board answered on old and new IPs. | This old networkd keeps the previous address until reboot. Reboot and confirm only the new address answers before connecting other boards. |
| Board MAC changed on every boot (locally administered, random). | No clash risk in practice, but the PC's neighbor cache may briefly point at the old MAC after a board reboots. |
| Receiver got nothing from board 2. | The firewall rule allowed only 192.168.50.2. Allow the whole board range, 192.168.50.2–.13. |
| `replay_fixture.py verify` assumed board 1. | Added `--fpga-id`; pass it with `--source-ip` for other boards. |

## Two boards through a switch — 2026-12-07

Boards 1 (.2) and 2 (.3) and the Windows receiver (UDP 5005) on one 100 Mbit/s
switch; all links negotiated 100 Mbit/s. Simulated N3 replay records only.

| Test | Result |
|---|---|
| Simultaneous one-packet replay | Both exact, each in its own log, correct ID and source IP. |
| Paced, concurrent: 500 packets per board at ~40/s, continuous sequences | 500/500 each, sequences 0–499, 0 lost, 0 wrong ID/IP, payload exact. |
| Flat out, concurrent: 4,000 × 1,400-byte packets per board (~82 Mbit/s each into one 100 Mbit/s link) | 2,942 and 1,549 received. The receiver's per-board loss count equalled the true missing count on each board; all received payloads intact. About 88 Mbit/s total reached the PC. |

Lessons: a 100 Mbit/s switch caps the total for all boards; the unpaced sender
can oversubscribe it, and UDP has no retransmission. Sequence-based loss counting
can't see packets lost after the last one received (board 1's final packet).

## Heartbeat packets — 2026-12-07

Added packet type 3 (see `multi_fpga_receiver/docs/packet-layout.md`). Built
natively on board 1 (gcc 4.9.3; C bridge self-test including the heartbeat byte
image passed) and installed on both boards (old sender kept as
`n3_udp_sender.orig`). Flat out through the switch, the receiver's lost count
now equals sent − received on each board (1,061 + 2,939 and 3,168 + 832 of
4,000); board 1's final packet was again lost and was caught by the stopped
heartbeat. Not yet run here: the C-sender integration tests in
`tests/test_n3_ethernet.py` (no C compiler on this Windows host); the
idle-board heartbeat path on hardware, which needs UIO mode.

## Board manager tool — 2026-12-07

`tools/n3_boards.py` (status / provision / start / stop), described in
README_WINDOWS section 5.5. Verified on boards 1 and 2: provision stored board
1's ID and refused a duplicate ID 2; a one-shot replay start/stop on both;
an endless `/dev/zero` stream stopped after about 3 s, after which
received + lost equalled the packets each sender reported (55,188 and 54,431)
and both `stopped` heartbeats arrived. The reboot path of provision (new
address) has not been run yet; it will be on the next new board.

## Quartus 19.1 build — 2026-12-14

The laptop already had Quartus Prime Lite 19.1 (Build 670) with Cyclone V, and
installing 23.1 needs 14 GB plus a MyAltera sign-in, so Athena LSB was built
with 19.1 first. Three failures, each fixed in the shared bridge:

- `n3_ethernet_bridge 1.0 not found`: `n3_ethernet_bridge_hw.tcl` required
  `qsys 23.1`, and 19.1 reported "can't find package qsys exactly 19.1" when
  that was tried too (seen with `ip-make-ipx --source-directory=rtl`). That
  number is the component API level, not the Quartus version. Intel's own
  19.1 IP declares 12.1–16.0; the bridge now declares `qsys 16.0`.
- `Error (10170) ... near text "localparam"`: 19.1 rejects a `localparam` in
  the parameter port list. `PTR_W` moved into the module body; same hardware.
- `n3_hps.qsys` needed no change: 19.1 loaded the 23.1-tagged `altera_hps`,
  `clock_source` and connections and generated them as its own versions.

Result: generation, UIO metadata and compilation succeeded; fitter successful;
no negative slack in any setup/hold corner; 2,036 ALMs (5%), 22 RAM blocks.
Expected critical warnings: 26 "will power up to High" from the original
`SRAM_main.vhd`, and 72 `HPS_DDR3_*` pins plus RZQ with no explicit location
(dedicated HPS pins placed by the fitter). All 120 GPIO/HSMC daughtercard pins
kept their assigned locations. The generated UIO record gives physical address
`0xff210000`, span `0x80`. The image has not been programmed onto a board yet.

USB-Blaster II on Windows 11: the DE10-Standard's square Type-B port next to the
power jack; the driver installed automatically and `jtagconfig` showed
`DE-SoC [USB-1]` with `SOCVHPS` and `02D020DD` (the Cyclone V SoC A6 JTAG ID).

Bench supply: the N3 notes ask for VDD 0.75 V / 100 mA and VDDPST 1.2 V /
500 mA limits. On an analog supply such as the GW Instek GPC-3030 the ammeter
shows the current actually flowing, not the limit, so set each limit by
unplugging the board, shorting that channel's terminals and turning CURRENT to
the limit. A channel showing C.C. with the board connected is drawing more than
its limit: stop and investigate before programming the FPGA.
