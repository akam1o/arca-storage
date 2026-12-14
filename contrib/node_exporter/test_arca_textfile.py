import subprocess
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

    def test_only_loaded_units_have_a_state(self):
        with patch.object(subprocess, "run") as run:
            for load, status, expected in [
                ("loaded", "active", "active"),
                ("loaded", "inactive", "inactive"),
                ("not-found", "inactive", None),
                ("masked", "inactive", None),
            ]:
                run.return_value.stdout = f"LoadState={load}\nActiveState={status}\n"
                self.assertEqual(arca.unit_state("api"), expected)
            run.side_effect = subprocess.TimeoutExpired("systemctl", 4)
            self.assertIsNone(arca.unit_state("api"))
            run.side_effect = subprocess.CalledProcessError(1, "systemctl")
            self.assertIsNone(arca.unit_state("api"))

    def test_standby_requires_confirmed_inactivity(self):
        row = ROW.replace("Primary/Secondary", "Secondary/Primary")
        for state in (None, "failed", "active", "activating"):
            with self.subTest(state=state):
                metrics = self.snapshot(row, False, [True, "inactive", state])
                self.assertFalse(metrics["services_healthy"])
                self.assertTrue(metrics["nfs_reachable"])

    def snapshot(self, row, mounted, answers):
        args = SimpleNamespace(minor=0, vip="192.0.2.1", unit=["api", "nfs"], mount="/")
        with (
            patch.object(Path, "read_text", return_value=row),
            patch.object(arca.os.path, "ismount", return_value=mounted),
            patch.object(arca, "succeeds", return_value=answers[0]),
            patch.object(arca, "unit_state", side_effect=answers[1:]),
        ):
            return arca.collect(args)

    def test_roles(self):
        active = self.snapshot(ROW, True, [True, "active", "active"])
        self.assertIn("free_percent", active)
        self.assertTrue(active["services_healthy"])
        standby = self.snapshot(
            ROW.replace("Primary/Secondary", "Secondary/Primary"),
            False,
            [True, "inactive", "inactive"],
        )
        self.assertTrue(standby["services_healthy"])
        self.assertTrue(standby["mount_healthy"])
        self.assertNotIn("free_percent", standby)
        failed = self.snapshot(ROW, False, [False, None, "active"])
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
