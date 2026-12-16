"""Unit tests for Dona self-updater, sunny-side-up egg icons, and macOS/Windows launchers."""

from __future__ import annotations

import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.updater import PROJECT_ROOT, update_dona


def _git(cmd: list[str], cwd: Path) -> str:
    res = subprocess.run(
        ["git", *cmd],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return res.stdout.strip()


class TestUpdaterAndAppBundle(unittest.TestCase):
    def test_icons_and_app_bundle_files_exist_and_are_valid(self) -> None:
        icons_dir = PROJECT_ROOT / "assets" / "icons"
        png = icons_dir / "sunny_egg.png"
        ico = icons_dir / "sunny_egg.ico"
        icns = icons_dir / "sunny_egg.icns"

        self.assertTrue(png.is_file())
        self.assertTrue(png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

        self.assertTrue(ico.is_file())
        ico_bytes = ico.read_bytes()
        self.assertEqual(ico_bytes[:4], b"\x00\x00\x01\x00")
        count = struct.unpack("<H", ico_bytes[4:6])[0]
        self.assertEqual(count, 6)

        self.assertTrue(icns.is_file())
        self.assertEqual(icns.read_bytes()[:4], b"icns")

        app_dir = PROJECT_ROOT / "Update Dona.app"
        plist = app_dir / "Contents" / "Info.plist"
        app_icns = app_dir / "Contents" / "Resources" / "sunny_egg.icns"
        app_exec = app_dir / "Contents" / "MacOS" / "update-dona"
        cmd_script = PROJECT_ROOT / "Update-Dona.command"
        bat_script = PROJECT_ROOT / "Update-Dona.bat"

        self.assertTrue(plist.is_file())
        self.assertIn("<string>sunny_egg</string>", plist.read_text(encoding="utf-8"))
        self.assertTrue(app_icns.is_file())
        self.assertEqual(app_icns.read_bytes(), icns.read_bytes())
        self.assertTrue(app_exec.is_file())
        self.assertTrue(os.access(app_exec, os.X_OK))
        self.assertTrue(cmd_script.is_file())
        self.assertTrue(os.access(cmd_script, os.X_OK))
        self.assertTrue(bat_script.is_file())
        self.assertIn("dona.updater", bat_script.read_text(encoding="utf-8"))

    def test_update_dona_pulls_new_commit_and_autostashes_dirty_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote = root / "remote.git"
            seed = root / "seed"
            local = root / "local"

            _git(["init", "--bare", "--initial-branch=main", str(remote)], root)
            _git(["clone", str(remote), str(seed)], root)
            _git(["config", "user.name", "Test"], seed)
            _git(["config", "user.email", "test@example.com"], seed)
            (seed / "hello.txt").write_text("v1\n", encoding="utf-8")
            _git(["add", "hello.txt"], seed)
            _git(["commit", "-m", "initial commit"], seed)
            _git(["push", "-u", "origin", "main"], seed)

            _git(["clone", str(remote), str(local)], root)
            _git(["config", "user.name", "Test"], local)
            _git(["config", "user.email", "test@example.com"], local)

            # Running when already current reports updated=False
            r0 = update_dona(local, sync_deps=False, register_reachy=False)
            self.assertTrue(r0["ok"])
            self.assertFalse(r0["updated"])

            # Push a new commit to remote, dirty a tracked file locally, then update_dona
            (seed / "hello.txt").write_text("v2\n", encoding="utf-8")
            _git(["commit", "-am", "upstream update v2"], seed)
            _git(["push", "origin", "main"], seed)

            (local / "hello.txt").write_text("local edit\n", encoding="utf-8")
            r1 = update_dona(local, sync_deps=False, register_reachy=False)
            self.assertTrue(r1["ok"])
            self.assertTrue(r1["updated"])
            self.assertTrue(r1["stashed"])
            self.assertEqual((local / "hello.txt").read_text(encoding="utf-8"), "v2\n")
            self.assertTrue(any("upstream update v2" in c for c in r1["commits"]))


if __name__ == "__main__":
    unittest.main()
