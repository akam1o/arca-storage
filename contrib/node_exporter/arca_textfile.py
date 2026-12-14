"""Single-active DRBD 8.4 and NFSv4 health for node_exporter's textfile collector."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def succeeds(*command):
    try:
        return (
            subprocess.run(
                command,
                check=False,
                timeout=4,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def unit_state(unit):
    try:
        result = subprocess.run(
            [
                "/usr/bin/systemctl",
                "show",
                "--property=LoadState",
                "--property=ActiveState",
                "--",
                unit,
            ],
            check=True,
            timeout=4,
            stdout=subprocess.PIPE,
            text=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"Cannot query {unit}: {exc}", file=sys.stderr)
        return None
    fields = dict(
        line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
    )
    if fields.get("LoadState") != "loaded":
        print(f"Unit {unit} is not loaded", file=sys.stderr)
        return None
    return fields.get("ActiveState")


def drbd_status(text, minor):
    line = next(
        (s for s in text.splitlines() if s.lstrip().startswith(f"{minor}: ")), ""
    )
    fields = dict(re.findall(r"(\w+):(\S+)", line))
    role = fields.get("ro", "")
    healthy = (
        fields.get("cs") == "Connected"
        and fields.get("ds") == "UpToDate/UpToDate"
        and role in ("Primary/Secondary", "Secondary/Primary")
    )
    return healthy, role.startswith("Primary/")


def collect(args):
    try:
        drbd = Path("/proc/drbd").read_text()
    except FileNotFoundError:
        drbd = ""
    healthy, primary = drbd_status(drbd, args.minor)
    nfs = succeeds("/usr/sbin/rpcinfo", "-n", "2049", "-t", args.vip, "100003", "4")
    states = [unit_state(unit) for unit in args.unit]
    expected = "active" if primary else "inactive"
    mounted = os.path.ismount(args.mount)
    metrics = {
        "drbd_healthy": healthy,
        "primary": primary,
        "nfs_reachable": nfs,
        "services_healthy": all(state == expected for state in states),
        "mount_healthy": mounted == primary,
    }
    if primary and mounted:
        usage = shutil.disk_usage(args.mount)
        metrics["free_percent"] = 100 * usage.free / usage.total
    return metrics


def publish(directory, metrics):
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
        try:
            for key, value in dict(metrics, collected_seconds=int(time.time())).items():
                name = f"arca_storage_{key}"
                tmp.write(f"# TYPE {name} gauge\n{name} {float(value)}\n")
            tmp.flush()
            os.fchmod(tmp.fileno(), 0o644)
            os.replace(tmp.name, directory / "arca.prom")
        finally:
            Path(tmp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minor", type=int, required=True)
    parser.add_argument("--mount", type=Path, required=True)
    parser.add_argument("--vip", required=True)
    parser.add_argument("--unit", action="append", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    args = parser.parse_args()
    publish(args.directory, collect(args))
