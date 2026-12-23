# Single-active boot recovery

This optional systemd service starts an existing two-node DRBD 8.4 pair after a
reboot. Both hosts attach their local resource. Only the configured preferred
host can promote, and only after it observes a connected protocol C pair with
both roles Secondary, both disks UpToDate and zero out-of-sync blocks. The
standby never takes over. The service exits if the peer is already Primary.

Use this only for a manually managed pair with a fixed preferred host. There is
no fencing. A status check cannot prevent a partition or a concurrent manual
promotion after the check. Never run another promotion mechanism, change the
preferred host independently, or promote manually while recovery is armed.
This service doesn't manage shutdown, failover, or client lock recovery.

As of v0.12.0 the DEB/RPM packages include the service and script at
`/usr/lib/systemd/system/arca-boot-recovery.service` and
`/usr/libexec/arca-storage/arca_boot.py`. The Ansible playbook enables recovery
by default for fresh manually managed two-node DRBD deployments: it records the
preferred node and filesystem UUIDs in `/etc/arca-storage/boot-recovery.json`
and enables the unit on both nodes. Set `arca_boot_recovery_enabled: false` to
disable it explicitly. Pacemaker-managed HA, single-node inventories, and
upgraded existing deployments keep their current behavior.

## Prerequisites

- Identical configuration on both nodes, stable distinct hostnames, single-primary
  DRBD with one numeric minor and no automatic promotion or split-brain discard.
  Pacemaker must be disabled and inactive or already running in maintenance mode.
  Keep STONITH configured. Review both nodes before enabling recovery.
- One dedicated VG on the DRBD device. Exclude the backing disk from LVM scans
  and disable independent VG activation, fstab mounts, DRBD startup, VIP assignment
  and NFS/API startup. Keep the existing service mount guards enabled.
- One host-network SVM with an IPv4 VIP and existing mount directories. The
  local Arca CLI must read the mounted state and return all volumes in one
  page. All must be Ready and match the configured data LVs and paths.
- Python 3.10+, systemd with Type=exec, drbd-utils, LVM with --devices support,
  util-linux, iproute2, iputils arping, rpcinfo, and the Arca CLI on the unit PATH.

## Configure

On the healthy primary record the existing LV names and filesystem UUIDs with
`findmnt -o SOURCE,TARGET,UUID`. Compare with `arca volume list --format json`.
Each entry below is an LV name, mount point and filesystem UUID in mount order.
Replace every example value. Update the list whenever volumes change.

```json
{
  "preferred": "storage-a",
  "standby": "storage-b",
  "resource": "r0",
  "vg": "vg_pool_01",
  "svm": "metrics",
  "interface": "eth0",
  "vip": "192.0.2.16/24",
  "wait_seconds": 1800,
  "mounts": [
    ["arca_state", "/var/lib/arca-storage", "11111111-1111-4111-8111-111111111111"],
    ["svmroot-metrics", "/exports/metrics", "22222222-2222-4222-8222-222222222222"],
    ["vol-metrics-data", "/exports/metrics/data", "33333333-3333-4333-8333-333333333333"]
  ]
}
```

Save the configuration as root-owned `/etc/arca-storage/boot-recovery.json`
on both hosts. With the package installed, only enabling the unit is needed;
the Ansible role generates this file and enables the unit for you.

```sh
sudo systemctl daemon-reload
sudo systemctl enable arca-boot-recovery.service
```

To install from this directory without packages, install the script and unit
manually instead:

```sh
sudo install -m 0755 arca_boot.py /usr/local/sbin/arca_boot.py
sudo install -m 0644 arca-boot-recovery.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable arca-boot-recovery.service
```

An `"enabled": false` entry in the JSON file also makes the service exit
without touching storage. The unit remains disabled on package installation.

Test first on an isolated pair. Boot the preferred host alone and verify
it stays Secondary. Boot its peer within the wait window, watch synchronization
and verify a single Primary, the mount UUIDs, VIP ownership, NFS client I/O and
authenticated API access. Repeat with the standby first and with a hold.
Validate the timeout case with an absent peer. Monitor the unit for failures,
DRBD roles and actual NFS reachability. An active unit alone doesn't imply
that storage is available.

## Maintenance and failure handling

Before maintenance, create `/etc/arca-storage/boot-recovery.hold` on **both**
hosts. Check `systemctl show arca-boot-recovery -p MainPID -p Result` and
`journalctl -u arca-boot-recovery`. Wait for any in-flight command to finish
and inspect both roles before touching storage. The hold blocks future starts
and is checked before promotion and VIP assignment. It does not shut down a
running stack. Remove both holds only when ready to arm the next boot.

The preferred host waits up to `wait_seconds` (default 1800) for the pair.
On timeout or command failure, inspect both nodes. The service never forces
promotion, formats disks, retries a partial startup or tears down resources.
A failure after promotion can leave mounted filesystems, a VIP or running
services. Keep both holds in place and use the site's manual recovery procedure
to reconcile them. To return to manual startup, disable the unit on both nodes
with `systemctl disable arca-boot-recovery.service`.
