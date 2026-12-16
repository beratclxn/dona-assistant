"""Self-contained git + virtual-environment updater for Dona."""

from __future__ import annotations

import argparse
from datetime import datetime
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _run_cmd(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )


def _venv_python(project_root: Path) -> Path:
    if platform.system() == "Windows":
        return project_root / ".venv" / "Scripts" / "python.exe"
    return project_root / ".venv" / "bin" / "python"


def ensure_windows_updater_shortcut(project_root: Path = PROJECT_ROOT) -> bool:
    """Create/update Windows `Update Dona.lnk` with the sunny-side-up egg icon."""
    if platform.system() != "Windows":
        return False
    bat_path = project_root / "Update-Dona.bat"
    ico_path = project_root / "assets" / "icons" / "sunny_egg.ico"
    lnk_path = project_root / "Update Dona.lnk"
    if not bat_path.exists() or not ico_path.exists():
        return False

    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{str(lnk_path)}'); "
        f"$sc.TargetPath = '{str(bat_path)}'; "
        f"$sc.WorkingDirectory = '{str(project_root)}'; "
        f"$sc.IconLocation = '{str(ico_path)},0'; "
        "$sc.Description = 'Update Dona from GitHub'; "
        "$sc.Save()"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps_script],
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0


def _sync_venv_dependencies(project_root: Path) -> tuple[bool, str]:
    venv_py = _venv_python(project_root)
    if not venv_py.exists():
        return False, f"Virtual environment not found at {venv_py}; run Setup-Dona first."

    is_win = platform.system() == "Windows"
    req_file = project_root / ("requirements-windows.txt" if is_win else "requirements.txt")
    uv_bin = shutil.which("uv")

    if req_file.exists():
        if uv_bin:
            cmd = [uv_bin, "pip", "install", "--python", str(venv_py), "-r", str(req_file)]
            if not is_win:
                cmd.append("reachy-mini[mujoco]")
        else:
            cmd = [str(venv_py), "-m", "pip", "install", "-r", str(req_file)]
            if not is_win:
                cmd.append("reachy-mini[mujoco]")
        res = _run_cmd(cmd, project_root)
        if res.returncode != 0:
            return False, (res.stderr or res.stdout).strip() or "Failed updating requirements in .venv"

    if uv_bin:
        ed_cmd = [uv_bin, "pip", "install", "--no-deps", "--python", str(venv_py), "-e", "."]
    else:
        ed_cmd = [str(venv_py), "-m", "pip", "install", "--no-deps", "-e", "."]
    ed_res = _run_cmd(ed_cmd, project_root)
    if ed_res.returncode != 0:
        return False, (ed_res.stderr or ed_res.stdout).strip() or "Failed refreshing editable dona package"
    return True, "Dependencies synced inside .venv."


def update_dona(
    project_root: Path = PROJECT_ROOT,
    *,
    branch: str = "main",
    remote: str = "origin",
    sync_deps: bool = True,
    register_reachy: bool = True,
) -> dict[str, Any]:
    """Pull latest changes from GitHub, update .venv dependencies, and re-register Reachy App."""
    root = Path(project_root).resolve()
    if not (root / ".git").exists():
        return {
            "ok": False,
            "error": (
                f"{root} is not a git clone (.git missing). "
                "Clone via: git clone https://github.com/beratclxn/dona-assistant.git"
            ),
            "updated": False,
            "stashed": False,
            "commits": [],
        }

    head_before_res = _run_cmd(["git", "rev-parse", "--short", "HEAD"], root)
    before_commit = head_before_res.stdout.strip() if head_before_res.returncode == 0 else "unknown"

    stashed = False
    stash_label = ""
    status_res = _run_cmd(["git", "status", "--porcelain", "--untracked-files=no"], root)
    if status_res.returncode == 0 and status_res.stdout.strip():
        stash_label = f"dona-auto-update {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        stash_res = _run_cmd(["git", "stash", "push", "-m", stash_label], root)
        if stash_res.returncode == 0:
            stashed = True

    fetch_res = _run_cmd(["git", "fetch", remote], root)
    if fetch_res.returncode != 0:
        err = (fetch_res.stderr or fetch_res.stdout).strip()
        return {
            "ok": False,
            "error": f"git fetch {remote} failed: {err}",
            "before_commit": before_commit,
            "after_commit": before_commit,
            "updated": False,
            "stashed": stashed,
            "stash_label": stash_label,
            "commits": [],
        }

    pull_res = _run_cmd(["git", "pull", "--ff-only", remote, branch], root)
    if pull_res.returncode != 0:
        err = (pull_res.stderr or pull_res.stdout).strip()
        return {
            "ok": False,
            "error": f"git pull --ff-only {remote} {branch} failed: {err}",
            "before_commit": before_commit,
            "after_commit": before_commit,
            "updated": False,
            "stashed": stashed,
            "stash_label": stash_label,
            "commits": [],
        }

    head_after_res = _run_cmd(["git", "rev-parse", "--short", "HEAD"], root)
    after_commit = head_after_res.stdout.strip() if head_after_res.returncode == 0 else before_commit
    updated = before_commit != after_commit

    commits: list[str] = []
    if updated:
        log_res = _run_cmd(["git", "log", "--oneline", f"{before_commit}..{after_commit}"], root)
        if log_res.returncode == 0:
            commits = [line.strip() for line in log_res.stdout.splitlines() if line.strip()]

    deps_status = "skipped"
    deps_ok = True
    if sync_deps:
        deps_ok, deps_status = _sync_venv_dependencies(root)

    reachy_status = "skipped"
    if register_reachy:
        venv_py = _venv_python(root)
        if venv_py.exists():
            reg_res = _run_cmd([str(venv_py), "-m", "dona.register_reachy_app"], root)
            reachy_status = "registered" if reg_res.returncode == 0 else "not found (open Reachy Mini Control once)"
        else:
            reachy_status = "skipped (.venv missing)"

    shortcut_ok = ensure_windows_updater_shortcut(root)

    return {
        "ok": bool(deps_ok or not _venv_python(root).exists()),
        "before_commit": before_commit,
        "after_commit": after_commit,
        "updated": updated,
        "stashed": stashed,
        "stash_label": stash_label,
        "commits": commits,
        "deps_status": deps_status,
        "reachy_status": reachy_status,
        "shortcut_created": shortcut_ok,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update Dona from GitHub origin/main.")
    parser.add_argument("--remote", default="origin", help="Git remote name (default: origin).")
    parser.add_argument("--branch", default="main", help="Git branch name (default: main).")
    parser.add_argument("--no-deps", action="store_true", help="Skip syncing .venv dependencies.")
    parser.add_argument("--no-reachy", action="store_true", help="Skip re-registering Reachy Mini Control app.")
    args = parser.parse_args(argv)

    print("==============================================")
    print("  Update Dona - GitHub Sync & App Updater")
    print("==============================================")
    print(f"Repository : {PROJECT_ROOT}")
    print(f"Target     : {args.remote}/{args.branch}")
    print()

    res = update_dona(
        PROJECT_ROOT,
        branch=args.branch,
        remote=args.remote,
        sync_deps=not args.no_deps,
        register_reachy=not args.no_reachy,
    )

    if res.get("stashed"):
        print(f"[NOTE] Stashed local tracked edits as: {res.get('stash_label')}")
        print("       Restore anytime with: git stash pop")

    if not res.get("ok"):
        print(f"[ERROR] {res.get('error') or res.get('deps_status')}")
        return 1

    if res.get("updated"):
        print(f"[OK] Updated {res['before_commit']} -> {res['after_commit']}:")
        for line in res.get("commits", []):
            print(f"     * {line}")
    else:
        print(f"[OK] Already up to date ({res.get('after_commit')}).")

    print(f"[OK] .venv      : {res.get('deps_status')}")
    print(f"[OK] Reachy App : {res.get('reachy_status')}")
    if res.get("shortcut_created"):
        print("[OK] Windows shortcut 'Update Dona.lnk' refreshed with sunny-side-up egg icon.")
    print("\nUpdate complete!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
