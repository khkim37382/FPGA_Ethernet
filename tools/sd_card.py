"""Copy a DE10 SD card on Windows: save a working card to an image, write it to other cards.

  list    show removable/USB disks (no admin needed)
  read    save a card's partitions to a compressed image (Administrator PowerShell)
  write   erase a card and write an image to it, then read it all back to verify (Administrator)

Only the partitioned part of the card is copied (MBR, preloader, FAT, ext4), so
a 4 GB card's image is about 1.6 GB raw and about 0.6 GB compressed. Each image
gets a .json sidecar with its exact size and SHA-256, which `write` checks.

Safety rules built in: only USB/removable disks, never the boot/system disk;
`write` shows the disk and asks you to type its number before erasing. Every
card in one USB reader reports the reader's serial number, so identify a card
by its size and partitions, not by serial. Keep images and backups out of Git.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

CHUNK = 4 << 20
BLOCK = 1 << 20  # repair granularity
FIRST = 1 << 20  # partition table region: written last so Windows sees no partitions mid-write


class CardError(RuntimeError):
    pass


def powershell_json(command: str):
    output = subprocess.check_output(["powershell", "-NoProfile", "-Command",
                                      f"{command} | ConvertTo-Json -Depth 4"], text=True)
    data = json.loads(output) if output.strip() else []
    return data if isinstance(data, list) else [data]


def disk_info(number: int) -> dict:
    disks = powershell_json(f"Get-Disk -Number {number} | Select-Object Number,FriendlyName,"
                            "SerialNumber,Size,BusType,IsBoot,IsSystem,PartitionStyle")
    if not disks:
        raise CardError(f"disk {number} not found")
    disk = disks[0]
    disk["Partitions"] = powershell_json(f"@(Get-Partition -DiskNumber {number} -ErrorAction SilentlyContinue | "
                                         "Select-Object PartitionNumber,Offset,Size,MbrType,DriveLetter)")
    return disk


def check_removable(disk: dict) -> None:
    if disk["IsBoot"] or disk["IsSystem"]:
        raise CardError(f"disk {disk['Number']} is a boot/system disk; refusing")
    if disk["BusType"] not in ("USB", "SD", "MMC"):
        raise CardError(f"disk {disk['Number']} bus is {disk['BusType']}, not a card reader; refusing")
    if not disk["Size"]:
        raise CardError(f"disk {disk['Number']} reports size 0: no card in that slot")


def describe(disk: dict) -> str:
    lines = [f"disk {disk['Number']}: {disk['FriendlyName']}  {disk['Size'] / 1e9:.2f} GB  "
             f"bus {disk['BusType']}  {disk['PartitionStyle']}"]
    for part in sorted(disk["Partitions"], key=lambda p: p["Offset"]):
        letter = f" {part['DriveLetter']}:" if part.get("DriveLetter") and str(part["DriveLetter"]).strip("\x00") else ""
        kind = {11: "FAT32", 12: "FAT32", 131: "Linux", 162: "preloader (0xA2)"}.get(part.get("MbrType"), f"type {part.get('MbrType')}")
        lines.append(f"    part {part['PartitionNumber']}: {kind:17} offset {part['Offset'] / 2**20:7.0f} MiB  "
                     f"size {part['Size'] / 2**20:7.0f} MiB{letter}")
    if not disk["Partitions"]:
        lines.append("    (no partitions)")
    return "\n".join(lines)


def require_admin() -> None:
    import ctypes
    if sys.platform == "win32" and not ctypes.windll.shell32.IsUserAnAdmin():
        raise CardError("raw card access needs an Administrator PowerShell")


def cmd_list(args) -> int:
    disks = powershell_json("Get-Disk | Where-Object { $_.BusType -in 'USB','SD','MMC' } | Select-Object Number")
    if not disks:
        print("No USB/SD card-reader disks found.")
        return 1
    for item in disks:
        print(describe(disk_info(int(item["Number"]))))
    return 0


def sidecar(image: Path) -> Path:
    return image.with_name(image.name + ".json")


def cmd_read(args) -> int:
    require_admin()
    disk = disk_info(args.disk)
    check_removable(disk)
    print(describe(disk))
    if not disk["Partitions"]:
        raise CardError("card has no partitions; nothing to copy")
    end = max(p["Offset"] + p["Size"] for p in disk["Partitions"])
    if args.out.exists():
        raise CardError(f"{args.out} already exists; choose a new name")
    print(f"reading {end:,} bytes (up to the end of the last partition) -> {args.out}")
    digest, done = hashlib.sha256(), 0
    with open(rf"\\.\PhysicalDrive{args.disk}", "rb", buffering=0) as src, \
            gzip.open(args.out, "wb", compresslevel=1) as dst:
        while done < end:
            chunk = src.read(min(CHUNK, end - done))
            if not chunk:
                raise CardError(f"card ended early at {done} bytes")
            dst.write(chunk)
            digest.update(chunk)
            done += len(chunk)
    info = {"bytes": done, "sha256": digest.hexdigest(), "source_disk": disk["FriendlyName"],
            "source_partitions": disk["Partitions"], "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    sidecar(args.out).write_text(json.dumps(info, indent=2) + "\n")
    print(f"saved {args.out} ({args.out.stat().st_size / 1e6:.0f} MB compressed)\nsha256 {info['sha256']}")
    return 0


def image_info(image: Path) -> dict:
    if sidecar(image).exists():
        return json.loads(sidecar(image).read_text())
    print("no .json sidecar; measuring the image (one pass) ...")
    digest, size = hashlib.sha256(), 0
    with gzip.open(image, "rb") as src:
        while chunk := src.read(CHUNK):
            digest.update(chunk)
            size += len(chunk)
    info = {"bytes": size, "sha256": digest.hexdigest()}
    sidecar(image).write_text(json.dumps(info, indent=2) + "\n")
    return info


def write_image(image: Path, device: str, size: int) -> None:
    """Write everything after the first MiB, then the first MiB (partition table) last."""
    with gzip.open(image, "rb") as src, open(device, "r+b", buffering=0) as dst:
        head = src.read(FIRST)
        dst.seek(FIRST)
        written = len(head)
        while chunk := src.read(CHUNK):
            dst.write(chunk)
            written += len(chunk)
            if written % (128 << 20) < CHUNK:
                print(f"  written {written / 2**20:5.0f} / {size / 2**20:.0f} MiB", flush=True)
        dst.seek(0)
        dst.write(head)


def compare(image: Path, device: str) -> tuple[str, list[int]]:
    digest, bad = hashlib.sha256(), []
    with gzip.open(image, "rb") as src, open(device, "rb", buffering=0) as card:
        offset = 0
        while expected := src.read(BLOCK):
            actual = card.read(len(expected))
            digest.update(actual)
            if actual != expected:
                bad.append(offset)
            offset += len(expected)
    return digest.hexdigest(), bad


def repair(image: Path, device: str, offsets: list[int]) -> None:
    wanted = set(offsets)
    with gzip.open(image, "rb") as src, open(device, "r+b", buffering=0) as dst:
        offset = 0
        while block := src.read(BLOCK):
            if offset in wanted:
                dst.seek(offset)
                dst.write(block)
            offset += len(block)


def cmd_write(args) -> int:
    info = image_info(args.image)
    if args.device_path:  # testing aid: a plain file standing in for a card
        device = str(args.device_path)
    else:
        require_admin()
        disk = disk_info(args.disk)
        check_removable(disk)
        if disk["Size"] < info["bytes"]:
            raise CardError(f"card holds {disk['Size']:,} bytes; image needs {info['bytes']:,}")
        print("This card will be ERASED:\n" + describe(disk))
        print(f"image: {args.image}  ({info['bytes']:,} bytes, sha256 {info['sha256'][:16]}...)")
        if not args.yes:
            typed = input(f"Type the disk number ({args.disk}) to erase it, anything else to cancel: ").strip()
            if typed != str(args.disk):
                print("cancelled; nothing was written")
                return 1
        # Removing the partitions dismounts their volumes, so Windows can't hold any region of the card.
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Clear-Disk -Number {args.disk} -RemoveData -RemoveOEM -Confirm:$false"], check=True)
        device = rf"\\.\PhysicalDrive{args.disk}"
    print("writing ...")
    write_image(args.image, device, info["bytes"])
    for attempt in range(3):
        print("verifying (reading the whole copy back) ...")
        digest, bad = compare(args.image, device)
        if not bad and digest == info["sha256"]:
            print(f"VERIFIED: card matches the image exactly (sha256 {digest})")
            if not args.device_path:
                subprocess.run(["powershell", "-NoProfile", "-Command", "Update-HostStorageCache"], check=False)
            return 0
        if attempt == 2:
            break
        print(f"  {len(bad)} block(s) differ; rewriting them")
        repair(args.image, device, bad)
    raise CardError("card still differs from the image after repairs; try another card or reader")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="show card-reader disks")
    p = actions.add_parser("read", help="save a card to a compressed image")
    p.add_argument("--disk", type=int, required=True)
    p.add_argument("--out", type=Path, required=True, help="new .img.gz file, outside the repository")
    p = actions.add_parser("write", help="erase a card and write an image to it")
    p.add_argument("--disk", type=int)
    p.add_argument("--image", type=Path, required=True)
    p.add_argument("--yes", action="store_true", help="skip the typed confirmation")
    p.add_argument("--device-path", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.action == "write" and args.disk is None and not args.device_path:
        parser.error("write needs --disk N")
    handlers = {"list": cmd_list, "read": cmd_read, "write": cmd_write}
    try:
        return handlers[args.action](args)
    except (CardError, OSError, subprocess.CalledProcessError, json.JSONDecodeError) as error:
        print(f"\nERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
