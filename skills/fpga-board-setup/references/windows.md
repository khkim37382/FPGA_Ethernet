# Windows laptop setup

Announce Windows and CPU architecture before acting. The workflow below is a
portability recipe; this session's physical run was performed from macOS.

## Inventory and tools

Use `$PSVersionTable` and
`[System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture` for host
information. A process architecture environment variable alone can describe an
emulated shell rather than the actual OS architecture.
Inspect disks with `Get-Disk`/`Get-Partition`, wired NICs with `Get-NetAdapter`
and `Get-NetIPConfiguration`, and console ports in Device Manager. Reidentify
media immediately before an authorized image write; preserve a backup and
verify readback. Do not translate a Mac disk number into a Windows disk number.
Use an appropriate Windows imager for the selected official whole-card image;
the Mac raw-device scripts and debugfs installation paths are not portable.

Use Python 3.10+ and OpenSSH Client if available; check `py -3 --version` and
`ssh -V`, installing missing tools through the user's normal setup process.
The N3 receiver/decoder use Python's standard library. Run the receiver with
native Windows Python for a direct cable unless WSL networking has been verified.

For Quartus builds/programming, check the exact Windows release, CPU architecture,
Quartus edition/version, Cyclone V support and USB-Blaster driver. Supported
Windows x64 and Windows on ARM are different cases. The N3 project targets
Quartus 23.1; do not silently replace it with the newest release. If the host
already has Quartus Lite 19.1 with Cyclone V, check for it first
(`C:\intelFPGA_lite\19.1`): it has built Athena LSB from the unchanged sources,
which saves a 14 GB install and a MyAltera sign-in.

## Reuse an already-provisioned DE10

The DE10 keeps its own ARM Linux SD image and FPGA configuration when moving
hosts. Neither becomes a Windows executable. Do not rebuild or reimage solely
because the laptop changed.

1. On the new PC, generate a dedicated supported SSH key, for example:

   ```powershell
   ssh-keygen -t ecdsa -b 256 -f "$env:USERPROFILE\.ssh\de10_n3"
   ```

2. Before disconnecting the trusted old host, append the new `.pub` key to
   `/home/root/.ssh/authorized_keys` on this DE10. Preserve authorized keys,
   root ownership, directory mode 700 and file mode 600. Verify the expected
   board host public key/fingerprint on the new host. Never publish private keys.
3. Configure the actual wired adapter as 192.168.50.1/24 if reusing the example
   board at 192.168.50.2. Do not assign 192.168.50.1 to two active hosts on the
   same network. No gateway/DNS is needed for the direct board link; keep the
   Internet route on its existing adapter.
4. Check `ping 192.168.50.2`, then
   `Test-NetConnection 192.168.50.2 -Port 22`, and log in with the new key:
   `ssh -i "$env:USERPROFILE\.ssh\de10_n3" root@192.168.50.2`.
   A blank console password does not override the board's key-only SSH policy.
5. Check the receiver port is free first (`Get-NetUDPEndpoint -LocalPort <port>`).
   National Instruments services commonly hold UDP 5000 (`nidmsrv`) and 5001
   (`lktsrv`), giving `WinError 10013`; the Windows README therefore uses UDP
   5005. Do not stop third-party services to free a port. Permit inbound UDP on
   the chosen port for the Python receiver on the acquisition interface/
   appropriate network profile. Keep the firewall enabled. Administrative
   adapter/firewall changes require the host's normal privilege mechanism.
6. From `N3-Codes-Ethernet/ethernet/multi_fpga_receiver`, run:

   ```powershell
   py -3 receiver.py --config config/direct_link_192_168_50_udp5005.json --log-dir ../logs/windows_run_001
   ```

7. On the DE10, point the ARM sender at the new receiver's actual address. For
   the already-installed simulated replay example:

   ```sh
   /home/root/n3-tools/n3_udp_sender --input /home/root/n3-tools/SIMULATED_records.bin --id 1 --dest 192.168.50.1 --port 5005
   ```

Stop and use a fresh receiver/log directory for the next replay. The sender
restarts its packet sequence at zero. Decode on Windows with `py -3` using the
same decoder arguments; choose the actual board variant for real acquisition.

Official Quartus host matrix:
https://www.altera.com/developers/software/os-support

## Human-operated setup without Codex

The N3 repository includes a standalone Windows README with PowerShell commands,
new-client SSH authorization, physical replay verification, Quartus GUI/CLI and
explicit custom boot/UIO gates:
https://github.com/khkim37382/FPGA_Ethernet/blob/main/README_WINDOWS.md

For a new client, resolve the authorization bootstrap before telling the user
to SSH: a newly generated private/public pair does not install itself on a
key-only board. Use the trusted old host or UART to append its public key.

## Reported DHCP/static-address conflict — 2026-11-16

The first Windows user reported `New-NetIPAddress: Inconsistent parameters
PolicyStore PersistentStore and Dhcp Enabled` (error 87). Do not claim its exact
cause was established or that a proposed fix ran successfully without output.
For the already-identified, dedicated adapter, the README now uses Microsoft's
`netsh interface ipv4 set address ... source=static ... gateway=none
store=persistent` to configure addressing in one operation, followed by actual
DHCP/address checks. Preserve the adapter backup and verify the selection first;
this replaces that adapter's IPv4 address/gateway setup, not Wi-Fi.

Microsoft documents that `Set-NetIPInterface -Dhcp` is stored in ActiveStore;
changing DHCP in PersistentStore has no effect. Do not repeatedly write DHCP
settings into both stores as a supposed repair. If applying the documented
fallback still fails, inspect the actual interface state/policy rather than
claiming success or resetting the entire network stack.

## Observed lessons — Windows x64, 2026-12-07

- Trigger: receiver bind failed with `WinError 10013` on 5000, then 5001.
  `Get-NetUDPEndpoint` showed NI Domain Service and NI Time Synchronization
  as owners. Resolution: UDP 5005 with a firewall rule scoped to the board
  address and adapter. Verified: 5-record replay exact match; a 5 s unthrottled
  stream received 53,659 of 53,839 datagrams (about 123 Mbit/s, 0.33% loss).
- Trigger: `New-NetIPAddress` returned "The object already exists". The host
  address was still on the disconnected onboard NIC from an earlier setup,
  while the board was on a USB adapter. Resolution: back up and move the
  address; Windows rejects one IPv4 address on two adapters.
- Trigger: board accepted root SSH with no key or password. The card was the
  stock Terasic Angstrom image with static eth0, not the prepared key-only
  card. Keep it on the isolated link; Stage A works, N3 acquisition does not.
- Elevation: adapter/firewall changes ran via an elevated PowerShell (UAC
  approved by the user), not by weakening the firewall.
