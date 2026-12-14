import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import arca_textfile as arca

ROW = " 0: cs:Connected ro:Primary/Secondary ds:UpToDate/UpToDate C r-----"


class HealthTests(unittest.TestCase):
    def test_replication(self):
        self.assertEqual(arca.drbd_status(ROW, 0), (True, True))
        for row in (
            "",
            ROW.replace("0:", "1:"),
            ROW.replace("Connected", "SyncSource"),
            ROW.replace("Secondary", "Primary"),
            ROW.replace("UpToDate", "Inconsistent"),
        ):
            self.assertFalse(arca.drbd_status(row, 0)[0])

    def snapshot(self, row, mounted, answers):
        args = SimpleNamespace(minor=0, vip="192.0.2.1", unit=["api", "nfs"], mount="/")
        with (
            patch.object(Path, "read_text", return_value=row),
            patch.object(arca.os.path, "ismount", return_value=mounted),
            patch.object(arca, "succeeds", side_effect=answers),
        ):
            return arca.collect(args)

    def test_roles(self):
        active = self.snapshot(ROW, True, [True, True, True])
        self.assertIn("free_percent", active)
        self.assertTrue(active["services_healthy"])
        standby = self.snapshot(
            ROW.replace("Primary/Secondary", "Secondary/Primary"),
            False,
            [True, False, False],
        )
        self.assertTrue(standby["services_healthy"])
        self.assertTrue(standby["mount_healthy"])
        self.assertNotIn("free_percent", standby)
        failed = self.snapshot(ROW, False, [False, False, True])
        for key in ("services_healthy", "nfs_reachable", "mount_healthy"):
            self.assertFalse(failed[key])
        self.assertNotIn("free_percent", failed)

    def test_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            arca.publish(directory, {"free_percent": 42})
            arca.publish(directory, {"primary": False})
            text = (directory / "arca.prom").read_text()
            self.assertNotIn("free_percent", text)
            self.assertIn("arca_storage_primary 0.0\n", text)
            self.assertIn("arca_storage_collected_seconds ", text)
