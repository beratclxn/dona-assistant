"""Unit tests for Dona self-updater, sunny-side-up egg icons, and macOS/Windows launchers."""

from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.updater import (
    PROJECT_ROOT,
    add_remote_fork,
    discover_github_forks,
    list_remote_branches,
    normalize_remote_url,
    parse_github_owner_repo,
    remove_remote_fork,
    switch_and_update_branch,
    update_dona,
)
from dona.updater_gui import build_source_choices
from dona.updater_ui import UpdaterHTTPServer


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

    def test_multi_branch_fork_switching_and_updater_http_ui(self) -> None:
        u1, n1 = normalize_remote_url("alice/dona-assistant")
        self.assertEqual(u1, "https://github.com/alice/dona-assistant.git")
        self.assertEqual(n1, "alice")
        u2, n2 = normalize_remote_url("https://github.com/BobDev/dona-assistant")
        self.assertEqual(u2, "https://github.com/BobDev/dona-assistant")
        self.assertEqual(n2, "BobDev")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            origin_bare = root / "origin.git"
            fork_bare = root / "fork.git"
            seed = root / "seed"
            fork_seed = root / "fork_seed"
            local = root / "local"

            _git(["init", "--bare", "--initial-branch=main", str(origin_bare)], root)
            _git(["clone", str(origin_bare), str(seed)], root)
            _git(["config", "user.name", "Owner"], seed)
            _git(["config", "user.email", "owner@example.com"], seed)
            (seed / "app.txt").write_text("main-v1\n", encoding="utf-8")
            _git(["add", "app.txt"], seed)
            _git(["commit", "-m", "main initial"], seed)
            _git(["push", "-u", "origin", "main"], seed)

            # Create a second branch on origin
            _git(["checkout", "-b", "teammate-ui"], seed)
            (seed / "app.txt").write_text("teammate-branch\n", encoding="utf-8")
            _git(["commit", "-am", "teammate UI tweak"], seed)
            _git(["push", "-u", "origin", "teammate-ui"], seed)

            # Create an independent user's fork repo with a feature branch
            _git(["init", "--bare", "--initial-branch=main", str(fork_bare)], root)
            _git(["clone", str(origin_bare), str(fork_seed)], root)
            _git(["config", "user.name", "Bob"], fork_seed)
            _git(["config", "user.email", "bob@example.com"], fork_seed)
            _git(["checkout", "-b", "bob-exp", "main"], fork_seed)
            (fork_seed / "app.txt").write_text("bob-fork-feature\n", encoding="utf-8")
            _git(["commit", "-am", "bob experimental branch"], fork_seed)
            _git(["push", str(fork_bare), "bob-exp"], fork_seed)

            _git(["clone", str(origin_bare), str(local)], root)
            _git(["config", "user.name", "User"], local)
            _git(["config", "user.email", "user@example.com"], local)

            # List origin branches
            listed = list_remote_branches(local, fetch=True)
            self.assertTrue(listed["ok"])
            refs = {b["ref"] for b in listed["branches"]}
            self.assertIn("origin/main", refs)
            self.assertIn("origin/teammate-ui", refs)

            # Add fork remote and switch to bob/bob-exp -> local branch bob-bob-exp
            added = add_remote_fork(local, str(fork_bare), name="bob")
            self.assertTrue(added["ok"])
            sw = switch_and_update_branch(
                local,
                remote="bob",
                branch="bob-exp",
                sync_deps=False,
                register_reachy=False,
            )
            self.assertTrue(sw["ok"])
            self.assertEqual(sw["local_branch"], "bob-bob-exp")
            self.assertEqual((local / "app.txt").read_text(encoding="utf-8"), "bob-fork-feature\n")

            # Launch UpdaterHTTPServer on ephemeral port and verify UI/API routes
            srv = UpdaterHTTPServer(("127.0.0.1", 0), local)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{srv.server_port}"
                html = urlopen(base + "/").read().decode("utf-8")
                self.assertIn("Update Dona", html)
                self.assertIn("GitHub Forks", html)
                self.assertIn("Discover Forks", html)

                icon = urlopen(base + "/icon.png").read()
                self.assertTrue(icon.startswith(b"\x89PNG\r\n\x1a\n"))

                forks_json = json.loads(urlopen(base + "/api/forks").read().decode("utf-8"))
                self.assertIn("forks", forks_json)

                br_json = json.loads(urlopen(base + "/api/branches?fetch=0").read().decode("utf-8"))
                self.assertTrue(br_json["ok"])
                self.assertTrue(any(b["ref"] == "bob/bob-exp" and b["is_current"] for b in br_json["branches"]))

                req = Request(
                    base + "/api/update",
                    data=json.dumps(
                        {
                            "remote": "origin",
                            "branch": "teammate-ui",
                            "sync_deps": False,
                            "register_reachy": False,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                upd_json = json.loads(urlopen(req).read().decode("utf-8"))
                self.assertTrue(upd_json["ok"])
                self.assertEqual((local / "app.txt").read_text(encoding="utf-8"), "teammate-branch\n")
            finally:
                srv.shutdown()
                srv.server_close()
                t.join(timeout=2.0)

            self.assertFalse(remove_remote_fork(local, "origin")["ok"])
            self.assertTrue(remove_remote_fork(local, "bob")["ok"])

    def test_parse_github_owner_repo_and_discover_forks(self) -> None:
        self.assertEqual(
            parse_github_owner_repo("https://github.com/beratclxn/dona-assistant.git"),
            ("beratclxn", "dona-assistant"),
        )
        self.assertEqual(
            parse_github_owner_repo("git@github.com:beratclxn/dona-assistant"),
            ("beratclxn", "dona-assistant"),
        )
        self.assertIsNone(parse_github_owner_repo("/tmp/local-bare-repo.git"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            _git(["init", repo.as_posix()], root)
            _git(["remote", "add", "origin", "https://github.com/beratclxn/dona-assistant.git"], repo)
            _git(["remote", "add", "alice", "https://github.com/alice/dona-assistant.git"], repo)

            fake_api = [
                {
                    "full_name": "alice/dona-assistant",
                    "clone_url": "https://github.com/alice/dona-assistant.git",
                    "default_branch": "main",
                    "pushed_at": "2026-12-16T09:00:00Z",
                    "owner": {"login": "alice"},
                },
                {
                    "full_name": "charlie/dona-assistant",
                    "clone_url": "https://github.com/charlie/dona-assistant.git",
                    "default_branch": "dev",
                    "pushed_at": "2026-12-15T18:00:00Z",
                    "owner": {"login": "charlie"},
                },
            ]
            res = discover_github_forks(repo, fetcher=lambda _url: fake_api)
            self.assertTrue(res["ok"])
            self.assertEqual(res["origin_repo"], "beratclxn/dona-assistant")
            self.assertEqual(len(res["forks"]), 2)
            self.assertTrue(res["forks"][0]["added"])
            self.assertEqual(res["forks"][0]["remote_name"], "alice")
            self.assertFalse(res["forks"][1]["added"])

            def _boom(_url: str):
                raise OSError("offline")

            err_res = discover_github_forks(repo, fetcher=_boom)
            self.assertFalse(err_res["ok"])
            self.assertIn("offline", err_res["error"])

    def test_updater_gui_source_choices_and_launcher_flags(self) -> None:
        remotes = [
            {"name": "zebra", "url": "https://github.com/zebra/dona-assistant.git"},
            {"name": "origin", "url": "https://github.com/beratclxn/dona-assistant.git"},
            {"name": "alice", "url": "https://github.com/alice/dona-assistant.git"},
        ]
        discovered_forks = [
            {
                "owner": "alice",
                "full_name": "alice/dona-assistant",
                "clone_url": "https://github.com/alice/dona-assistant.git",
                "default_branch": "main",
                "added": True,
                "remote_name": "alice",
            },
            {
                "owner": "charlie",
                "full_name": "charlie/dona-assistant",
                "clone_url": "https://github.com/charlie/dona-assistant.git",
                "default_branch": "dev",
                "added": False,
                "remote_name": "fork-charlie",
            },
        ]
        choices = build_source_choices(remotes, discovered_forks)
        keys = [item["key"] for item in choices]
        self.assertEqual(
            keys,
            ["__all__", "remote:origin", "remote:alice", "remote:zebra", "fork:charlie/dona-assistant"],
        )
        self.assertTrue(choices[1]["added"])
        self.assertFalse(choices[4]["added"])
        self.assertEqual(choices[4]["remote"], "fork-charlie")

        app_exec = (PROJECT_ROOT / "Update Dona.app" / "Contents" / "MacOS" / "update-dona").read_text(encoding="utf-8")
        cmd_launcher = (PROJECT_ROOT / "Update-Dona.command").read_text(encoding="utf-8")
        bat_launcher = (PROJECT_ROOT / "Update-Dona.bat").read_text(encoding="utf-8")
        self.assertIn("--gui", app_exec)
        self.assertIn("--gui", cmd_launcher)
        self.assertIn("--gui", bat_launcher)


if __name__ == "__main__":
    unittest.main()
