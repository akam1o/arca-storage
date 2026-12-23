import json
import subprocess
import unittest
from unittest.mock import patch

import arca_boot as boot

PAIR = (
    "0: cs:Connected ro:Secondary/Secondary ds:UpToDate/UpToDate C r-----\n ns:0 oos:0"
)
ACTIVE = PAIR.replace("ro:Secondary", "ro:Primary")
WAIT = PAIR.replace("Connected", "SyncSource").replace("oos:0", "oos:123")


class Recovery(unittest.TestCase):
    def setUp(self):
        self.c = {
            "preferred": "a",
            "standby": "b",
            "resource": "r0",
            "vg": "vg",
            "svm": "vm",
            "interface": "eth0",
            "vip": "192.0.2.3/24",
            "mounts": [
                ["state", "/var/lib/arca-storage", "1" * 36],
                ["root", "/exports/vm", "2" * 36],
                ["data", "/exports/vm/data", "3" * 36],
            ],
        }
        self.records = {
            "next_cursor": None,
            "items": [
                {
                    "svm": "vm",
                    "status": {
                        "phase": "Ready",
                        "lv_path": "/dev/vg/data",
                        "mount_path": "/exports/vm/data",
                    },
                }
            ],
        }
        self.commands = []
        self.overrides = {}
        self.rows = iter(["", WAIT, PAIR, PAIR, ACTIVE, ACTIVE])
        self.hold = False
        self.mock("arca_boot.run", side_effect=self.command)
        self.mock("arca_boot.STATUS").read_text.side_effect = lambda: next(self.rows)
        self.mock("arca_boot.time.sleep")
        self.mock("arca_boot.os.path.lexists", side_effect=lambda _: self.hold)
        self.mock("arca_boot.os.path.ismount", return_value=False)
        self.mock(
            "arca_boot.Path.resolve", autospec=True, side_effect=lambda p, **kw: p
        )

    def mock(self, target, **kwargs):
        p = patch(target, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def command(self, *args):
        self.commands.append(" ".join(args))
        if args in self.overrides:
            return self.overrides[args]
        if args[:2] == ("systemctl", "show"):
            return {
                "ActiveState": "inactive",
                "LoadState": "loaded",
                "UnitFileState": "disabled",
            }[args[3]]
        if args[:2] == ("drbdadm", "sh-dev"):
            return "/dev/drbd0"
        if args[0] == "pvs":
            return "vg"
        if args[:2] == ("ip", "-j"):
            return "[]"
        if args[0] == "arca":
            return json.dumps(self.records)
        for lv, target, uuid in self.c["mounts"]:
            if args[-1] in ("/dev/vg/" + lv, target):
                return uuid
        return ""

    def test_cold_start(self):
        boot.recover(self.c, "a")
        steps = [
            self.commands.index(command)
            for command in [
                "drbdadm up r0",
                "drbdadm primary r0",
                "vgchange -ay --devices /dev/drbd0 vg",
                "mount -o noatime /dev/vg/state /var/lib/arca-storage",
                "mount -o noatime /dev/vg/root /exports/vm",
                "mount -o noatime /dev/vg/data /exports/vm/data",
                "arca volume list --format json",
                "arping -D -I eth0 -c 3 192.0.2.3",
                "ip addr add 192.0.2.3/24 dev eth0",
                "systemctl start nfs-ganesha-host@vm.service arca-storage-api.service",
                "rpcinfo -T tcp 192.0.2.3 100003 4",
            ]
        ]
        self.assertEqual(steps, sorted(steps))

    def test_standby_only_attaches(self):
        boot.recover(self.c, "b")
        self.assertEqual(self.commands[-1], "drbdadm up r0")

    def test_peer_primary(self):
        self.rows = iter([PAIR, PAIR.replace("/Secondary", "/Primary")])
        boot.recover(self.c, "a")
        self.assertNotIn("drbdadm primary r0", self.commands)
        self.assertNotIn("drbdadm up r0", self.commands)

    def test_hold(self):
        self.hold = True
        with self.assertRaisesRegex(RuntimeError, "hold"):
            boot.recover(self.c, "a")
        self.assertFalse(self.commands)

    def test_managed_cluster(self):
        self.overrides[
            ("systemctl", "show", "-p", "ActiveState", "--value", "pacemaker")
        ] = "active"
        with self.assertRaisesRegex(RuntimeError, "maintenance"):
            boot.recover(self.c, "a")

    def test_pair_lost(self):
        self.rows = iter(["", PAIR, WAIT])
        with self.assertRaisesRegex(RuntimeError, "before promotion"):
            boot.recover(self.c, "a")
        self.assertNotIn("drbdadm primary r0", self.commands)

    def test_disconnect_after_mount(self):
        self.rows = iter(["", PAIR, PAIR, ACTIVE, WAIT])
        with self.assertRaisesRegex(RuntimeError, "before publication"):
            boot.recover(self.c, "a")
        self.assertFalse(any(x.startswith("ip addr add") for x in self.commands))

    def test_wrong_uuid(self):
        self.overrides[("blkid", "-s", "UUID", "-o", "value", "/dev/vg/data")] = "wrong"
        with self.assertRaisesRegex(RuntimeError, "Unexpected filesystem"):
            boot.recover(self.c, "a")
        self.assertFalse(any(x.startswith("mount ") for x in self.commands))

    def test_missing_volume(self):
        self.records["items"] = []
        with self.assertRaisesRegex(RuntimeError, "inventory"):
            boot.recover(self.c, "a")
        self.assertFalse(any(x.startswith("ip addr add") for x in self.commands))

    def test_duplicate_address(self):
        def fail(*args):
            if args[:2] == ("arping", "-D"):
                raise subprocess.CalledProcessError(1, args)
            return self.command(*args)

        boot.run.side_effect = fail
        with self.assertRaises(subprocess.CalledProcessError):
            boot.recover(self.c, "a")
        self.assertFalse(any(x.startswith("ip addr add") for x in self.commands))

    def test_unhealthy(self):
        for token in ("cs:Connected", "ds:UpToDate/UpToDate", "oos:0", " C "):
            self.assertFalse(
                boot.synced(PAIR.replace(token, " "), "Secondary/Secondary")
            )
        with self.assertRaises(RuntimeError):
            boot.wait_for_pair("0", 0)

    def test_wrong_vg(self):
        self.overrides[("pvs", "--noheadings", "-o", "vg_name", "/dev/drbd0")] = "other"
        with self.assertRaisesRegex(RuntimeError, "configured VG"):
            boot.recover(self.c, "a")
        self.assertFalse(any(x.startswith("vgchange") for x in self.commands))

    def test_local_vip(self):
        self.overrides[("ip", "-j", "-4", "addr", "show")] = (
            '[{"addr_info":[{"local":"192.0.2.3"}]}]'
        )
        with self.assertRaisesRegex(RuntimeError, "VIP already"):
            boot.recover(self.c, "a")

    def test_disabled_configuration_is_ignored(self):
        self.c["enabled"] = False
        boot.recover(self.c, "a")
        self.assertFalse(self.commands)

    def test_non_boolean_enabled_rejected(self):
        self.c["enabled"] = "yes"
        with self.assertRaisesRegex(RuntimeError, "boolean enabled"):
            boot.recover(self.c, "a")
        self.assertFalse(self.commands)

    def test_waiting_hold_blocks_promotion(self):
        boot.time.sleep.side_effect = lambda _: setattr(self, "hold", True)
        with self.assertRaisesRegex(RuntimeError, "hold"):
            boot.recover(self.c, "a")
        self.assertNotIn("drbdadm primary r0", self.commands)
