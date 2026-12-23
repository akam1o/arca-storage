"""Boot a manually managed, two-node, single-primary DRBD 8.4 installation."""

import argparse
import ipaddress
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

HOLD = Path("/etc/arca-storage/boot-recovery.hold")
STATUS = Path("/proc/drbd")


def run(*args):
    print("+", *args, flush=True)
    return subprocess.run(
        args, check=True, text=True, stdout=subprocess.PIPE, timeout=120
    ).stdout.strip()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def validate(c, host):
    if "enabled" in c:
        require(type(c["enabled"]) is bool, "Expected boolean enabled")
    for key in ("preferred", "standby", "resource", "vg", "interface", "svm"):
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", c[key]), key)
    require(
        c["preferred"] != c["standby"] and host in (c["preferred"], c["standby"]),
        "Unexpected node or duplicate names",
    )
    timeout = c.get("wait_seconds", 1800)
    require(type(timeout) is int and timeout > 0, "Expected positive wait_seconds")
    require("/" in c["vip"], "Specify a VIP prefix")
    ipaddress.IPv4Interface(c["vip"])
    require(len(c["mounts"]) >= 3, "Expected state, SVM root and data")
    targets = []
    for lv, target, uuid in c["mounts"]:
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", lv), "Invalid LV")
        require(re.fullmatch(r"[a-fA-F0-9-]{36}", uuid), "Invalid filesystem UUID")
        targets.append(target)
    root = "/exports/" + c["svm"]
    require(targets[:2] == ["/var/lib/arca-storage", root], "Invalid mount order")
    require(len(set(targets)) == len(targets), "Duplicate mount")
    for target in targets[2:]:
        require(
            str(Path(target).parent) == root and Path(target).name != "..",
            "Invalid data mount",
        )


def units(c):
    return ("nfs-ganesha-host@" + c["svm"] + ".service", "arca-storage-api.service")


def guard(c):
    require(not os.path.lexists(HOLD), "Maintenance hold")
    for unit in units(c):
        require(
            run("systemctl", "show", "-p", "LoadState", "--value", unit) == "loaded",
            f"Missing unit {unit}",
        )
        require(
            run("systemctl", "show", "-p", "ActiveState", "--value", unit)
            == "inactive",
            f"{unit} not inactive",
        )
    state = run("systemctl", "show", "-p", "ActiveState", "--value", "pacemaker")
    if state == "active":
        props = run("pcs", "property", "config", "maintenance-mode")
        require(
            re.search(r"(?m)^\s*maintenance-mode=true\s*$", props),
            "Pacemaker must be in maintenance mode",
        )
    else:
        require(
            state == "inactive"
            and run("systemctl", "show", "-p", "UnitFileState", "--value", "pacemaker")
            in ("disabled", "masked"),
            "Pacemaker may manage resources",
        )


def status(minor):
    rows = re.split(r"(?m)^\s*(\d+):\s+", STATUS.read_text())
    entries = dict(zip(rows[1::2], rows[2::2]))
    return entries.get(minor, "")


def synced(row, role):
    return all(
        token in row.split()
        for token in (
            "cs:Connected",
            "ro:" + role,
            "ds:UpToDate/UpToDate",
            "oos:0",
            "C",
        )
    )


def wait_for_pair(minor, deadline):
    while time.monotonic() < deadline:
        row = status(minor)
        if synced(row, "Secondary/Secondary"):
            return True
        if "ro:Secondary/Primary" in row.split():
            return False
        require(
            "ro:Secondary/Secondary" in row.split()
            or "ro:Secondary/Unknown" in row.split(),
            "Unexpected DRBD role",
        )
        require(not os.path.lexists(HOLD), "Maintenance hold")
        time.sleep(5)
    raise RuntimeError("DRBD did not reach Connected, UpToDate/UpToDate and oos:0")


def check_exports(c):
    result = json.loads(run("arca", "volume", "list", "--format", "json"))
    require(not result["next_cursor"], "Incomplete volume list")
    expected = {(f"/dev/{c['vg']}/{lv}", target) for lv, target, _ in c["mounts"][2:]}
    ready = set()
    for item in result["items"]:
        state = item["status"]
        require(
            item["svm"] == c["svm"] and state["phase"] == "Ready",
            "Unexpected SVM or volume state",
        )
        ready.add((state["lv_path"], state["mount_path"]))
    require(expected == ready, "Mount configuration differs from Arca inventory")


def mount_volumes(c, dev):
    require(
        run("pvs", "--noheadings", "-o", "vg_name", dev) == c["vg"],
        "DRBD device does not back the configured VG",
    )
    run("vgchange", "-ay", "--devices", dev, c["vg"])
    for lv, _, uuid in c["mounts"]:
        device = f"/dev/{c['vg']}/{lv}"
        require(
            run("blkid", "-s", "UUID", "-o", "value", device) == uuid,
            f"Unexpected filesystem on {device}",
        )
    for lv, target, uuid in c["mounts"]:
        device = f"/dev/{c['vg']}/{lv}"
        require(
            Path(target).resolve(strict=True) == Path(target)
            and not os.path.ismount(target),
            f"Unsafe mount point {target}",
        )
        run("mount", "-o", "noatime", device, target)
        require(
            run("findmnt", "-n", "-o", "UUID", "--mountpoint", target) == uuid,
            f"Unexpected mount at {target}",
        )
    check_exports(c)


def recover(c, host):
    validate(c, host)
    if not c.get("enabled", True):
        print("Boot recovery disabled by configuration", flush=True)
        return
    guard(c)
    resource = c["resource"]
    dev = run("drbdadm", "sh-dev", resource)
    match = re.fullmatch(r"/dev/drbd(\d+)", dev)
    require(match, "Expected one numeric DRBD device")
    minor = match[1]
    run("modprobe", "drbd")
    if status(minor).strip() in ("", "cs:Unconfigured"):
        run("drbdadm", "up", resource)
    if host != c["preferred"]:
        return
    print("Waiting for synchronized secondaries", flush=True)
    if not wait_for_pair(minor, time.monotonic() + c.get("wait_seconds", 1800)):
        print("Peer already primary, skipping promotion")
        return
    guard(c)
    require(
        synced(status(minor), "Secondary/Secondary"), "Pair changed before promotion"
    )
    run("drbdadm", "primary", resource)
    require(synced(status(minor), "Primary/Secondary"), "Promotion not confirmed")
    mount_volumes(c, dev)
    addr = str(ipaddress.IPv4Interface(c["vip"]).ip)
    interface = c["interface"]
    addresses = json.loads(run("ip", "-j", "-4", "addr", "show"))
    require(
        all(
            entry["local"] != addr for link in addresses for entry in link["addr_info"]
        ),
        "VIP already configured locally",
    )
    run("arping", "-D", "-I", interface, "-c", "3", addr)
    guard(c)
    require(
        synced(status(minor), "Primary/Secondary"), "Pair changed before publication"
    )
    run("ip", "addr", "add", c["vip"], "dev", interface)
    run("arping", "-U", "-I", interface, "-c", "3", addr)
    run("systemctl", "start", *units(c))
    for unit in units(c):
        run("systemctl", "is-active", unit)
    run("rpcinfo", "-T", "tcp", addr, "100003", "4")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    args = parser.parse_args()
    recover(json.loads(args.config.read_text()), socket.gethostname())
