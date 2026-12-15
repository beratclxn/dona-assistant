"""Tests for dona.register_reachy_app discovery and entry-point checks."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from dona.register_reachy_app import (
    _discover_reachy_parent_dirs,
    _parent_dir_from_python_exe,
    verify_dona_entry_point,
)


class TestRegisterReachyApp(unittest.TestCase):
    def test_parent_dir_from_python_exe_windows_and_posix(self) -> None:
        win_exe = Path("C:/Users/user/AppData/Local/com.pollen-robotics.reachy-mini/.venv/Scripts/python.exe")
        self.assertEqual(
            _parent_dir_from_python_exe(win_exe, windows=True),
            Path("C:/Users/user/AppData/Local/com.pollen-robotics.reachy-mini"),
        )
        posix_exe = Path("/Users/user/Library/Application Support/com.pollen-robotics.reachy-mini/apps_venv/bin/python")
        self.assertEqual(
            _parent_dir_from_python_exe(posix_exe, windows=False),
            Path("/Users/user/Library/Application Support/com.pollen-robotics.reachy-mini"),
        )

    def test_discover_finds_existing_apps_venv_and_daemon_only_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "Local"
            # Case 1: apps_venv already exists
            dir_with_apps = local / "com.pollen-robotics.reachy-mini"
            apps_py = dir_with_apps / "apps_venv" / "Scripts" / "python.exe"
            apps_py.parent.mkdir(parents=True)
            apps_py.write_text("", encoding="utf-8")

            # Case 2: only daemon .venv exists (apps_venv not created yet)
            dir_daemon_only = local / "Reachy Mini Control"
            daemon_py = dir_daemon_only / ".venv" / "Scripts" / "python.exe"
            daemon_py.parent.mkdir(parents=True)
            daemon_py.write_text("", encoding="utf-8")
            (dir_daemon_only / ".venv" / "Lib" / "site-packages" / "reachy_mini").mkdir(parents=True)

            # Case 3: unrelated directory without reachy_mini
            unrelated = local / "SomeOtherApp"
            unrelated_py = unrelated / ".venv" / "Scripts" / "python.exe"
            unrelated_py.parent.mkdir(parents=True)
            unrelated_py.write_text("", encoding="utf-8")

            found = _discover_reachy_parent_dirs(
                windows=True,
                env={"LOCALAPPDATA": str(local), "APPDATA": str(root / "Roaming")},
                include_live_probe=False,
            )
            resolved_found = {p.resolve() for p in found}
            self.assertIn(dir_with_apps.resolve(), resolved_found)
            self.assertIn(dir_daemon_only.resolve(), resolved_found)
            self.assertNotIn(unrelated.resolve(), resolved_found)

    def test_verify_dona_entry_point_in_current_venv(self) -> None:
        self.assertTrue(verify_dona_entry_point(Path(sys.executable)))


if __name__ == "__main__":
    unittest.main()
