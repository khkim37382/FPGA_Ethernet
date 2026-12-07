"""Manage the N3 senders on every DE10 board from this computer.

  status      show each board: reachable, stored ID, address, sender running
  provision   give a freshly cloned card its own address and ID (one board at a time)
  start       start the sender on every reachable board, all at once
  stop        stop them all (each sends its 'stopped' heartbeats) and show their summaries

Board IDs and addresses come from the receiver config, so the boards, the
receiver and this tool always agree: ID N lives at the config's address for N.
Each board also stores its ID in /etc/n3-board-id; start refuses a board whose
stored ID does not match its address.

Standard library only. Uses the system `ssh`/`scp` clients. Remote commands are
sent as a script on stdin, so nothing depends on Windows argument quoting.

SSH note: the boards run the stock Terasic image (root, no password) and cloned
cards share one SSH host key, so host-key checking is disabled for these
addresses. Use this only on the isolated board network.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import shlex
import socket
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ETHERNET = REPO / "N3-Codes-Ethernet" / "ethernet"
DEFAULT_CONFIG = ETHERNET / "multi_fpga_receiver" / "config" / "direct_link_192_168_50_udp5005.json"
REPO_SENDER = ETHERNET / "build" / "arm-linux" / "n3_udp_sender"
REMOTE_DIR = "/home/root/n3-tools"
REMOTE_SENDER = f"{REMOTE_DIR}/n3_udp_sender"
NETWORK_FILE = "/etc/systemd/network/10-eth0.network"
ID_FILE = "/etc/n3-board-id"
PID_FILE = "/tmp/n3_sender.pid"
LOG_FILE = "/tmp/n3_sender.log"
FACTORY_IP = "192.168.50.2"  # address on every freshly cloned card
# On Windows use the built-in OpenSSH explicitly: Git Bash's ssh may come first on PATH and
# would treat "NUL" as an ordinary file name.
_WINDOWS_OPENSSH = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH"
if sys.platform == "win32" and (_WINDOWS_OPENSSH / "ssh.exe").exists():
    SSH_BIN, SCP_BIN, NULL_FILE = str(_WINDOWS_OPENSSH / "ssh.exe"), str(_WINDOWS_OPENSSH / "scp.exe"), "NUL"
else:
    SSH_BIN, SCP_BIN, NULL_FILE = "ssh", "scp", "/dev/null"
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o", "StrictHostKeyChecking=no",
               "-o", f"UserKnownHostsFile={NULL_FILE}", "-o", "LogLevel=ERROR"]


class BoardError(RuntimeError):
    pass


def load_boards(config_path: Path) -> tuple[dict[int, str], str, int]:
    raw = json.loads(config_path.read_text())
    boards = {int(item["id"]): str(item["ip"]) for item in raw["fpgas"]}
    dest = raw["computer"].get("bind_ip", "0.0.0.0")
    if dest == "0.0.0.0":
        raise BoardError(f"{config_path} binds 0.0.0.0; the senders need the receiver's actual address")
    return boards, dest, int(raw["computer"]["udp_port"])


def reachable(ip: str, timeout: float = 0.8) -> bool:
    try:
        with socket.create_connection((ip, 22), timeout=timeout):
            return True
    except OSError:
        return False


def ssh(ip: str, script: str, timeout: float = 60) -> subprocess.CompletedProcess:
    """Run a POSIX shell script on the board, fed through stdin (no argument quoting involved).

    Sent as bytes: Windows text-mode pipes would turn LF into CRLF and break the board's shell.
    """
    result = subprocess.run([SSH_BIN, *SSH_OPTIONS, f"root@{ip}", "sh -s"], input=script.encode(),
                            capture_output=True, timeout=timeout)
    return subprocess.CompletedProcess(result.args, result.returncode,
                                       result.stdout.decode(errors="replace").replace("\r\n", "\n"),
                                       result.stderr.decode(errors="replace").replace("\r\n", "\n"))


def scp_to(ip: str, local: Path, remote: str) -> None:
    result = subprocess.run([SCP_BIN, "-O", *SSH_OPTIONS, str(local), f"root@{ip}:{remote}"],
                            capture_output=True, text=True, timeout=120)
    if result.returncode:
        raise BoardError(f"copy to {ip} failed: {result.stderr.strip()}")


def select(boards: dict[int, str], wanted: str | None) -> dict[int, str]:
    if not wanted:
        return boards
    ids = {int(part) for part in wanted.split(",") if part.strip()}
    unknown = ids - boards.keys()
    if unknown:
        raise BoardError(f"IDs not in config: {sorted(unknown)}")
    return {i: boards[i] for i in sorted(ids)}


def parallel(boards: dict[int, str], work) -> dict[int, object]:
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(boards))) as pool:
        futures = {i: pool.submit(work, i, ip) for i, ip in boards.items()}
        results = {}
        for i, future in futures.items():
            try:
                results[i] = future.result()
            except Exception as exc:  # report per board, keep the rest
                results[i] = exc
        return results


STATUS_SCRIPT = f"""
id=$(cat {ID_FILE} 2>/dev/null || echo none)
addr=$(ip -4 -o addr show eth0 | sed -n 's/.*inet \\([0-9.]*\\/[0-9]*\\).*/\\1/p' | tr '\\n' ' ')
pid=$(cat {PID_FILE} 2>/dev/null)
if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then run="running pid $pid"; else run="not running"; fi
sum=$(sha256sum {REMOTE_SENDER} 2>/dev/null | cut -c1-12)
echo "id=$id|addr=$addr|sender=$run|binary=${{sum:-missing}}|uptime=$(cut -d. -f1 /proc/uptime)s"
"""


def cmd_status(args) -> int:
    boards, _, _ = load_boards(args.config)
    boards = select(boards, args.boards)
    up = parallel(boards, lambda i, ip: reachable(ip))

    def query(i, ip):
        if not up[i]:
            return None
        result = ssh(ip, STATUS_SCRIPT, timeout=20)
        if result.returncode:
            raise BoardError(result.stderr.strip() or "ssh failed")
        return dict(part.split("=", 1) for part in result.stdout.strip().split("|"))

    info = parallel(boards, query)
    repo_hash = hashlib.sha256(REPO_SENDER.read_bytes()).hexdigest()[:12] if REPO_SENDER.exists() else None
    print(f"{'ID':>2}  {'address':15} {'state':10} {'stored id':9} {'eth0':20} {'sender':20} binary")
    problems = 0
    for i, ip in boards.items():
        row = info[i]
        if row is None:
            print(f"{i:2d}  {ip:15} offline")
            continue
        if isinstance(row, Exception):
            problems += 1
            print(f"{i:2d}  {ip:15} ERROR     {row}")
            continue
        notes = []
        if row["id"] != str(i):
            notes.append(f"stored ID {row['id']} != {i}: run provision --id {i}")
        if row["addr"].split() != [f"{ip}/24"]:
            notes.append("unexpected eth0 addresses (reboot if just provisioned)")
        if repo_hash and row["binary"] not in (repo_hash, "missing"):
            notes.append("sender differs from the repo build")
        if row["binary"] == "missing":
            notes.append("sender missing: run provision")
        problems += bool(notes)
        print(f"{i:2d}  {ip:15} {'online':10} {row['id']:9} {row['addr']:20} {row['sender']:20} "
              f"{row['binary']}" + (f"  <- {'; '.join(notes)}" if notes else ""))
    return 1 if problems else 0


def cmd_provision(args) -> int:
    boards, _, _ = load_boards(args.config)
    if args.id not in boards:
        raise BoardError(f"ID {args.id} is not in {args.config}")
    target, source = boards[args.id], args.from_ip
    if target != source and reachable(target):
        raise BoardError(f"{target} (ID {args.id}) already answers. Another board has that address; "
                         "disconnect it, or provision a different ID.")
    if not reachable(source):
        raise BoardError(f"no board answers at {source}. Connect ONLY the new board directly to this computer.")
    print(f"Provisioning the board at {source} as ID {args.id} ({target}).")
    print("Make sure it is the only board connected: every fresh card starts at the same address.")

    probe = ssh(source, f"echo mac=$(cat /sys/class/net/eth0/address)"
                        f"\"|id=$(cat {ID_FILE} 2>/dev/null || echo none)\""
                        f"\"|sum=$(sha256sum {REMOTE_SENDER} 2>/dev/null | cut -d' ' -f1)\"", timeout=20)
    if probe.returncode:
        raise BoardError(f"ssh to {source} failed: {probe.stderr.strip()}")
    found = dict(part.split("=", 1) for part in probe.stdout.strip().split("|"))
    print(f"  board MAC {found['mac']}; stored ID now: {found['id']}")

    repo_hash = hashlib.sha256(REPO_SENDER.read_bytes()).hexdigest()
    if found["sum"] != repo_hash:
        print("  installing the repo's sender (keeping any existing one as n3_udp_sender.orig)")
        result = ssh(source, f"mkdir -p {REMOTE_DIR}; cd {REMOTE_DIR}; "
                             "[ -f n3_udp_sender ] && [ ! -f n3_udp_sender.orig ] && mv n3_udp_sender n3_udp_sender.orig; true")
        if result.returncode:
            raise BoardError(result.stderr.strip())
        scp_to(source, REPO_SENDER, REMOTE_SENDER)
        ssh(source, f"chmod 755 {REMOTE_SENDER}")

    script = f"""
set -e
echo {args.id} > {ID_FILE}
sed -i 's#^Address=.*#Address={target}/24#' {NETWORK_FILE}
grep -q '^Address={target}/24$' {NETWORK_FILE}
sync
echo ok
"""
    result = ssh(source, script, timeout=30)
    if result.returncode or "ok" not in result.stdout:
        raise BoardError(f"writing settings failed: {result.stderr.strip() or result.stdout.strip()}")
    if source == target:
        print(f"  stored ID {args.id}; address unchanged. Done.")
        return 0

    print(f"  settings written; rebooting so only {target} is active ...")
    ssh(source, "(sleep 1; reboot) >/dev/null 2>&1 &", timeout=20)
    time.sleep(10)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and not reachable(target):
        time.sleep(2)
    if not reachable(target):
        raise BoardError(f"board did not come back at {target} within 2 minutes; check it on a direct cable")
    time.sleep(2)
    check = ssh(target, f"cat {ID_FILE}; ip -4 -o addr show eth0 | wc -l", timeout=30)
    values = check.stdout.split()
    if check.returncode or values[:2] != [str(args.id), "1"]:
        raise BoardError(f"verification failed after reboot: {check.stdout.strip()} {check.stderr.strip()}")
    if reachable(source):
        raise BoardError(f"something still answers at {source}; was another board connected?")
    print(f"  verified: ID {args.id} answers only at {target}. Done.")
    return 0


def start_script(board_id: int, dest: str, port: int, batch: int, heartbeat_ms: int, source: str) -> str:
    sender = " ".join(shlex.quote(part) for part in [
        REMOTE_SENDER, "--id", str(board_id), "--dest", dest, "--port", str(port),
        "--batch", str(batch), "--heartbeat-ms", str(heartbeat_ms), *source.split(" ", 1)])
    return f"""
stored=$(cat {ID_FILE} 2>/dev/null)
if [ "$stored" != "{board_id}" ]; then echo "ERROR: board stores ID '$stored', expected {board_id}; run provision"; exit 3; fi
old=$(cat {PID_FILE} 2>/dev/null)
if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then echo "ERROR: a sender is already running (pid $old); stop it first"; exit 4; fi
nohup {sender} </dev/null >{LOG_FILE} 2>&1 &
pid=$!
echo $pid > {PID_FILE}
sleep 1
if kill -0 $pid 2>/dev/null; then echo "STARTED pid $pid"; exit 0; fi
if grep -q '^fpga=' {LOG_FILE}; then echo "FINISHED $(grep '^fpga=' {LOG_FILE})"; exit 0; fi
echo "ERROR: sender exited:"; cat {LOG_FILE}; exit 5
"""


def cmd_start(args) -> int:
    boards, dest, port = load_boards(args.config)
    boards = select(boards, args.boards)
    if args.input and args.uio:
        raise BoardError("give --input or --uio, not both")
    source = f"--input {args.input}" if args.input else f"--uio {args.uio}"
    up = parallel(boards, lambda i, ip: reachable(ip))
    online = {i: ip for i, ip in boards.items() if up[i]}
    if not online:
        raise BoardError("no boards answer")
    if args.boards and len(online) != len(boards):
        raise BoardError(f"not reachable: {sorted(set(boards) - set(online))}")
    print(f"Starting {len(online)} board(s) -> {dest}:{port}: {', '.join(map(str, online))}")
    results = parallel(online, lambda i, ip: ssh(ip, start_script(i, dest, port, args.batch, args.heartbeat_ms, source)))
    failed = 0
    for i, result in results.items():
        text = str(result) if isinstance(result, Exception) else (result.stdout.strip() or result.stderr.strip())
        failed += isinstance(result, Exception) or result.returncode != 0
        print(f"  {i:2d} {online[i]:15} {text}")
    return 1 if failed else 0


STOP_SCRIPT = f"""
pid=$(cat {PID_FILE} 2>/dev/null)
if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
  kill -TERM "$pid"
  n=0; while kill -0 "$pid" 2>/dev/null && [ $n -lt 30 ]; do usleep 100000; n=$((n+1)); done
  if kill -0 "$pid" 2>/dev/null; then echo "ERROR: pid $pid did not stop"; exit 6; fi
  state=stopped
else
  state="was not running"
fi
rm -f {PID_FILE}
echo "$state | $(grep '^fpga=' {LOG_FILE} 2>/dev/null | tail -1)$(grep -v '^fpga=' {LOG_FILE} 2>/dev/null | tail -2 | tr '\\n' ' ')"
"""


def cmd_stop(args) -> int:
    boards, _, _ = load_boards(args.config)
    boards = select(boards, args.boards)
    up = parallel(boards, lambda i, ip: reachable(ip))
    online = {i: ip for i, ip in boards.items() if up[i]}
    if not online:
        raise BoardError("no boards answer")
    results = parallel(online, lambda i, ip: ssh(ip, STOP_SCRIPT, timeout=30))
    failed = 0
    for i, result in results.items():
        text = str(result) if isinstance(result, Exception) else (result.stdout.strip() or result.stderr.strip())
        failed += isinstance(result, Exception) or result.returncode != 0
        print(f"  {i:2d} {online[i]:15} {text}")
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG,
                        help="receiver config holding board IDs/addresses and the receiver address/port")
    parser.add_argument("--boards", help="comma-separated IDs (default: every board that answers)")
    parser.add_argument("--key", type=Path, help="SSH private key, for cards that require key login")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="show every board")
    p = actions.add_parser("provision", help="set a freshly cloned board's address and ID")
    p.add_argument("--id", type=int, required=True)
    p.add_argument("--from-ip", default=FACTORY_IP, help=f"where the board answers now (default {FACTORY_IP})")
    p = actions.add_parser("start", help="start every sender")
    p.add_argument("--input", help="replay a records file already on the boards")
    p.add_argument("--uio", help="read live FPGA data from this UIO device, e.g. /dev/uio0")
    p.add_argument("--batch", type=int, default=50)
    p.add_argument("--heartbeat-ms", type=int, default=1000)
    actions.add_parser("stop", help="stop every sender and show its summary")
    args = parser.parse_args()
    if args.action == "start" and not (args.input or args.uio):
        parser.error("start needs --input FILE or --uio /dev/uioN")
    if args.key:
        if not args.key.exists():
            parser.error(f"key file not found: {args.key}")
        SSH_OPTIONS[:0] = ["-i", str(args.key), "-o", "IdentitiesOnly=yes"]
    handlers = {"status": cmd_status, "provision": cmd_provision, "start": cmd_start, "stop": cmd_stop}
    try:
        return handlers[args.action](args)
    except (BoardError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError, KeyError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
