"""Self-contained git + virtual-environment updater (CLI & multi-branch/fork UI) for Dona."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_SHORTHAND_RE = re.compile(r"^([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")
_SAFE_REMOTE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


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


def list_remotes(project_root: Path = PROJECT_ROOT) -> list[dict[str, str]]:
    """Return configured git remotes as [{'name': ..., 'url': ...}]."""
    root = Path(project_root).resolve()
    if not (root / ".git").exists():
        return []
    res = _run_cmd(["git", "remote", "-v"], root)
    if res.returncode != 0:
        return []
    remotes: dict[str, str] = {}
    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and "(fetch)" in line:
            remotes[parts[0]] = parts[1]
        elif len(parts) >= 2 and parts[0] not in remotes:
            remotes[parts[0]] = parts[1]
    ordered = sorted(remotes.keys(), key=lambda n: (0 if n == "origin" else 1, n.lower()))
    return [{"name": name, "url": remotes[name]} for name in ordered]


def get_repo_status(project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Return current branch, commit, dirty status, and configured remotes."""
    root = Path(project_root).resolve()
    if not (root / ".git").exists():
        return {
            "is_git": False,
            "root": str(root),
            "current_branch": "",
            "current_commit": "",
            "current_subject": "",
            "upstream": "",
            "dirty": False,
            "dirty_files": [],
            "remotes": [],
        }

    branch_res = _run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], root)
    current_branch = branch_res.stdout.strip() if branch_res.returncode == 0 else ""

    commit_res = _run_cmd(["git", "rev-parse", "--short", "HEAD"], root)
    current_commit = commit_res.stdout.strip() if commit_res.returncode == 0 else ""

    subj_res = _run_cmd(["git", "log", "-1", "--format=%s"], root)
    current_subject = subj_res.stdout.strip() if subj_res.returncode == 0 else ""

    up_res = _run_cmd(["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], root)
    upstream = up_res.stdout.strip() if up_res.returncode == 0 else ""

    dirty_res = _run_cmd(["git", "status", "--porcelain", "--untracked-files=no"], root)
    dirty_files = [line.strip() for line in dirty_res.stdout.splitlines() if line.strip()] if dirty_res.returncode == 0 else []

    return {
        "is_git": True,
        "root": str(root),
        "current_branch": current_branch,
        "current_commit": current_commit,
        "current_subject": current_subject,
        "upstream": upstream,
        "dirty": bool(dirty_files),
        "dirty_files": dirty_files,
        "remotes": list_remotes(root),
    }


def list_remote_branches(
    project_root: Path = PROJECT_ROOT,
    *,
    fetch: bool = True,
) -> dict[str, Any]:
    """Fetch (optional) and list all remote branches across origin and added forks."""
    root = Path(project_root).resolve()
    status = get_repo_status(root)
    if not status["is_git"]:
        return {
            "ok": False,
            "error": (
                f"{root} is not a git clone (.git missing). "
                "Clone via: git clone https://github.com/beratclxn/dona-assistant.git"
            ),
            "status": status,
            "branches": [],
            "fetch_warning": None,
        }

    fetch_warning: str | None = None
    if fetch:
        fetch_res = _run_cmd(["git", "fetch", "--all", "--prune"], root)
        if fetch_res.returncode != 0:
            fetch_warning = (fetch_res.stderr or fetch_res.stdout).strip() or "git fetch --all returned warnings."

    fmt = "%(refname:short)%09%(objectname:short)%09%(authorname)%09%(committerdate:relative)%09%(subject)"
    ref_res = _run_cmd(
        ["git", "for-each-ref", "--sort=-committerdate", f"--format={fmt}", "refs/remotes"],
        root,
    )
    if ref_res.returncode != 0:
        return {
            "ok": False,
            "error": (ref_res.stderr or ref_res.stdout).strip() or "Failed listing remote branches.",
            "status": status,
            "branches": [],
            "fetch_warning": fetch_warning,
        }

    current_branch = status["current_branch"]
    upstream = status["upstream"]
    branches: list[dict[str, Any]] = []

    for raw in ref_res.stdout.splitlines():
        cols = raw.split("\t", 4)
        if len(cols) < 5:
            continue
        ref_short, commit_short, author, rel_date, subject = cols
        if "/" not in ref_short:
            continue
        remote_name, branch_name = ref_short.split("/", 1)
        if branch_name == "HEAD":
            continue

        local_name = branch_name if remote_name == "origin" else f"{remote_name}-{branch_name}"
        is_current = (upstream == ref_short) or (
            remote_name == "origin" and current_branch == branch_name and (not upstream or upstream == ref_short)
        )
        branches.append(
            {
                "ref": ref_short,
                "remote": remote_name,
                "branch": branch_name,
                "local_branch": local_name,
                "commit": commit_short,
                "author": author,
                "date_relative": rel_date,
                "subject": subject,
                "is_current": is_current,
            }
        )

    branches.sort(
        key=lambda b: (
            0 if b["ref"] == "origin/main" else (1 if b["remote"] == "origin" else 2),
        )
    )

    return {
        "ok": True,
        "status": get_repo_status(root),
        "branches": branches,
        "fetch_warning": fetch_warning,
    }


def normalize_remote_url(raw: str) -> tuple[str, str]:
    """Normalize a GitHub shorthand (`user/repo`) or git URL and suggest a safe remote name."""
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Repository URL or username/repo cannot be empty.")

    m = _SHORTHAND_RE.match(cleaned)
    if m:
        owner, repo = m.group(1), m.group(2)
        url = f"https://github.com/{owner}/{repo}.git"
        safe_name = _SAFE_REMOTE_NAME_RE.sub("-", owner).strip(".-") or "fork"
        return url, safe_name

    # HTTPS/SSH URL: extract owner segment if present, else fallback to stem.
    default_name = "fork"
    https_match = re.match(r"^https?://[^/]+/([^/]+)/[^/]+", cleaned, re.IGNORECASE)
    ssh_match = re.match(r"^git@[^:]+:([^/]+)/[^/]+", cleaned, re.IGNORECASE)
    if https_match:
        default_name = https_match.group(1)
    elif ssh_match:
        default_name = ssh_match.group(1)
    else:
        stem = Path(cleaned.rstrip("/")).stem
        if stem:
            default_name = stem

    safe_name = _SAFE_REMOTE_NAME_RE.sub("-", default_name).strip(".-") or "fork"
    return cleaned, safe_name


def parse_github_owner_repo(remote_url: str) -> tuple[str, str] | None:
    """Extract (owner, repo) from an HTTPS or SSH GitHub remote URL."""
    cleaned = remote_url.strip().rstrip("/")
    m_https = re.match(r"^https?://(?:www\.)?github\.com/([^/]+)/([^/]+?)(?:\.git)?$", cleaned, re.IGNORECASE)
    if m_https:
        return m_https.group(1), m_https.group(2)
    m_ssh = re.match(r"^git@github\.com:([^/]+)/([^/]+?)(?:\.git)?$", cleaned, re.IGNORECASE)
    if m_ssh:
        return m_ssh.group(1), m_ssh.group(2)
    return None


def discover_github_forks(
    project_root: Path = PROJECT_ROOT,
    *,
    timeout_sec: float = 8.0,
    fetcher: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Discover public GitHub forks of `origin` and cross-reference configured remotes."""
    root = Path(project_root).resolve()
    remotes = list_remotes(root)
    origin_entry = next((r for r in remotes if r["name"] == "origin"), None)
    if origin_entry is None:
        return {
            "ok": False,
            "origin_repo": None,
            "forks": [],
            "error": "No 'origin' remote configured.",
        }

    parsed = parse_github_owner_repo(origin_entry["url"])
    if parsed is None:
        return {
            "ok": False,
            "origin_repo": None,
            "forks": [],
            "error": f"Origin URL is not a standard GitHub repo: {origin_entry['url']}",
        }

    owner, repo = parsed
    origin_repo = f"{owner}/{repo}"
    api_url = f"https://api.github.com/repos/{owner}/{repo}/forks?sort=newest&per_page=30"

    try:
        if fetcher is not None:
            raw_items = fetcher(api_url)
        else:
            headers = {
                "User-Agent": "Dona-Updater",
                "Accept": "application/vnd.github+json",
            }
            token = os.environ.get("GITHUB_TOKEN", "").strip()
            if token:
                headers["Authorization"] = f"Bearer {token}"
            req = Request(api_url, headers=headers)
            with urlopen(req, timeout=timeout_sec) as resp:
                raw_items = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return {
            "ok": False,
            "origin_repo": origin_repo,
            "forks": [],
            "error": f"Could not query GitHub forks API: {exc}",
        }

    if not isinstance(raw_items, list):
        return {
            "ok": False,
            "origin_repo": origin_repo,
            "forks": [],
            "error": "Unexpected GitHub API response format.",
        }

    # Map normalized remote URLs/slugs -> configured remote name
    remote_by_slug: dict[str, str] = {}
    remote_by_url: dict[str, str] = {}
    for r in remotes:
        remote_by_url[r["url"].rstrip("/").removesuffix(".git").lower()] = r["name"]
        slug = parse_github_owner_repo(r["url"])
        if slug is not None:
            remote_by_slug[f"{slug[0].lower()}/{slug[1].lower()}"] = r["name"]

    forks: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        owner_obj = item.get("owner") or {}
        fork_owner = str(owner_obj.get("login") or "").strip()
        full_name = str(item.get("full_name") or "").strip()
        clone_url = str(item.get("clone_url") or item.get("html_url") or "").strip()
        if not fork_owner or not clone_url:
            continue
        matched_remote = remote_by_slug.get(full_name.lower()) or remote_by_url.get(
            clone_url.rstrip("/").removesuffix(".git").lower()
        )
        forks.append(
            {
                "owner": fork_owner,
                "full_name": full_name or f"{fork_owner}/{repo}",
                "clone_url": clone_url,
                "default_branch": str(item.get("default_branch") or "main"),
                "pushed_at": str(item.get("pushed_at") or ""),
                "stargazers_count": int(item.get("stargazers_count") or 0),
                "added": matched_remote is not None,
                "remote_name": matched_remote,
            }
        )

    return {
        "ok": True,
        "origin_repo": origin_repo,
        "forks": forks,
    }


def add_remote_fork(
    project_root: Path = PROJECT_ROOT,
    url: str = "",
    name: str | None = None,
) -> dict[str, Any]:
    """Add another user's fork/remote and fetch its branches."""
    root = Path(project_root).resolve()
    if not (root / ".git").exists():
        return {"ok": False, "error": f"{root} is not a git repository."}

    try:
        norm_url, default_name = normalize_remote_url(url)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    remote_name = _SAFE_REMOTE_NAME_RE.sub("-", (name or "").strip()).strip(".-") or default_name
    if remote_name.lower() == "origin":
        return {"ok": False, "error": "Cannot overwrite 'origin'. Choose a teammate/fork nickname instead."}

    existing = {r["name"]: r["url"] for r in list_remotes(root)}
    if remote_name in existing:
        if existing[remote_name].rstrip("/") == norm_url.rstrip("/"):
            fetch_res = _run_cmd(["git", "fetch", remote_name, "--prune"], root)
            if fetch_res.returncode != 0:
                return {"ok": False, "error": (fetch_res.stderr or fetch_res.stdout).strip()}
            return {"ok": True, "remote": remote_name, "url": norm_url, "reused": True}
        remote_name = f"{remote_name}-fork"

    add_res = _run_cmd(["git", "remote", "add", remote_name, norm_url], root)
    if add_res.returncode != 0:
        return {"ok": False, "error": (add_res.stderr or add_res.stdout).strip() or "git remote add failed."}

    fetch_res = _run_cmd(["git", "fetch", remote_name, "--prune"], root)
    if fetch_res.returncode != 0:
        _run_cmd(["git", "remote", "remove", remote_name], root)
        err = (fetch_res.stderr or fetch_res.stdout).strip() or "Could not fetch from fork URL."
        return {"ok": False, "error": f"Failed fetching '{norm_url}': {err}"}

    return {"ok": True, "remote": remote_name, "url": norm_url, "reused": False}


def remove_remote_fork(project_root: Path = PROJECT_ROOT, name: str = "") -> dict[str, Any]:
    """Remove a custom fork remote (never removes origin)."""
    root = Path(project_root).resolve()
    clean = name.strip()
    if not clean or clean == "origin":
        return {"ok": False, "error": "Cannot remove 'origin'."}
    res = _run_cmd(["git", "remote", "remove", clean], root)
    if res.returncode != 0:
        return {"ok": False, "error": (res.stderr or res.stdout).strip() or f"Failed removing remote '{clean}'."}
    return {"ok": True, "remote": clean}


def switch_and_update_branch(
    project_root: Path = PROJECT_ROOT,
    *,
    remote: str = "origin",
    branch: str = "main",
    sync_deps: bool = True,
    register_reachy: bool = True,
    force_reset: bool = False,
) -> dict[str, Any]:
    """Switch to (or stay on) a remote branch, fast-forward/pull it, and sync .venv & Reachy App."""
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
    branch_before_res = _run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], root)
    before_branch = branch_before_res.stdout.strip() if branch_before_res.returncode == 0 else ""

    stashed = False
    stash_label = ""
    status_res = _run_cmd(["git", "status", "--porcelain", "--untracked-files=no"], root)
    if status_res.returncode == 0 and status_res.stdout.strip():
        stash_label = f"dona-auto-update {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        stash_res = _run_cmd(["git", "stash", "push", "-m", stash_label], root)
        if stash_res.returncode == 0:
            stashed = True

    fetch_res = _run_cmd(["git", "fetch", remote, "--prune"], root)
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

    remote_ref = f"refs/remotes/{remote}/{branch}"
    verify_res = _run_cmd(["git", "show-ref", "--verify", "--quiet", remote_ref], root)
    if verify_res.returncode != 0:
        return {
            "ok": False,
            "error": f"Remote branch '{remote}/{branch}' was not found.",
            "before_commit": before_commit,
            "after_commit": before_commit,
            "updated": False,
            "stashed": stashed,
            "stash_label": stash_label,
            "commits": [],
        }

    target_ref = f"{remote}/{branch}"
    local_branch = branch if remote == "origin" else f"{remote}-{branch}"
    has_local = _run_cmd(["git", "show-ref", "--verify", "--quiet", f"refs/heads/{local_branch}"], root).returncode == 0

    if has_local:
        if before_branch != local_branch:
            co_res = _run_cmd(["git", "checkout", local_branch], root)
            if co_res.returncode != 0:
                return {
                    "ok": False,
                    "error": f"git checkout {local_branch} failed: {(co_res.stderr or co_res.stdout).strip()}",
                    "before_commit": before_commit,
                    "after_commit": before_commit,
                    "updated": False,
                    "stashed": stashed,
                    "stash_label": stash_label,
                    "commits": [],
                }
        if force_reset:
            merge_res = _run_cmd(["git", "reset", "--hard", target_ref], root)
        else:
            merge_res = _run_cmd(["git", "merge", "--ff-only", target_ref], root)
            if merge_res.returncode != 0:
                err = (merge_res.stderr or merge_res.stdout).strip()
                return {
                    "ok": False,
                    "diverged": True,
                    "error": f"Branch '{local_branch}' cannot fast-forward to '{target_ref}': {err}",
                    "before_commit": before_commit,
                    "after_commit": before_commit,
                    "remote": remote,
                    "branch": branch,
                    "local_branch": local_branch,
                    "updated": False,
                    "stashed": stashed,
                    "stash_label": stash_label,
                    "commits": [],
                }
        if merge_res.returncode != 0:
            err = (merge_res.stderr or merge_res.stdout).strip()
            return {
                "ok": False,
                "error": f"Failed updating '{local_branch}': {err}",
                "before_commit": before_commit,
                "after_commit": before_commit,
                "updated": False,
                "stashed": stashed,
                "stash_label": stash_label,
                "commits": [],
            }
    else:
        co_res = _run_cmd(["git", "checkout", "-B", local_branch, "--track", target_ref], root)
        if co_res.returncode != 0:
            return {
                "ok": False,
                "error": f"git checkout -B {local_branch} failed: {(co_res.stderr or co_res.stdout).strip()}",
                "before_commit": before_commit,
                "after_commit": before_commit,
                "updated": False,
                "stashed": stashed,
                "stash_label": stash_label,
                "commits": [],
            }

    head_after_res = _run_cmd(["git", "rev-parse", "--short", "HEAD"], root)
    after_commit = head_after_res.stdout.strip() if head_after_res.returncode == 0 else before_commit
    updated = (before_commit != after_commit) or (before_branch != local_branch)

    commits: list[str] = []
    if before_commit != after_commit:
        log_res = _run_cmd(["git", "log", "-n", "25", "--oneline", f"{before_commit}..{after_commit}"], root)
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
        "before_branch": before_branch,
        "local_branch": local_branch,
        "remote": remote,
        "branch": branch,
        "updated": updated,
        "stashed": stashed,
        "stash_label": stash_label,
        "commits": commits,
        "deps_status": deps_status,
        "reachy_status": reachy_status,
        "shortcut_created": shortcut_ok,
        "status": get_repo_status(root),
    }


def update_dona(
    project_root: Path = PROJECT_ROOT,
    *,
    branch: str = "main",
    remote: str = "origin",
    sync_deps: bool = True,
    register_reachy: bool = True,
) -> dict[str, Any]:
    """Pull latest changes from GitHub, update .venv dependencies, and re-register Reachy App."""
    return switch_and_update_branch(
        project_root=project_root,
        remote=remote,
        branch=branch,
        sync_deps=sync_deps,
        register_reachy=register_reachy,
        force_reset=False,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update Dona from GitHub branches & forks.")
    parser.add_argument("--remote", default="origin", help="Git remote name (default: origin).")
    parser.add_argument("--branch", default="main", help="Git branch name (default: main).")
    parser.add_argument("--no-deps", action="store_true", help="Skip syncing .venv dependencies.")
    parser.add_argument("--no-reachy", action="store_true", help="Skip re-registering Reachy Mini Control app.")
    parser.add_argument("--gui", action="store_true", help="Open the native desktop installer window.")
    parser.add_argument("--ui", action="store_true", help="Open the local browser interface to pick branches & forks.")
    parser.add_argument("--cli", action="store_true", help="Force terminal-only mode.")
    parser.add_argument("--port", type=int, default=8787, help="Port for updater web UI (default: 8787).")
    args = parser.parse_args(argv)

    if args.gui and not args.cli:
        try:
            from dona.updater_gui import run_updater_gui

            return run_updater_gui(PROJECT_ROOT)
        except Exception as exc:
            print(f"[WARN] Desktop GUI unavailable ({exc}); falling back to terminal updater.")

    if args.ui and not args.cli:
        from dona.updater_ui import run_updater_ui

        return run_updater_ui(PROJECT_ROOT, preferred_port=args.port)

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
        print(f"[OK] Updated {res['before_commit']} -> {res['after_commit']} ({res.get('local_branch')}):")
        for line in res.get("commits", []):
            print(f"     * {line}")
    else:
        print(f"[OK] Already up to date ({res.get('after_commit')} on {res.get('local_branch')}).")

    print(f"[OK] .venv      : {res.get('deps_status')}")
    print(f"[OK] Reachy App : {res.get('reachy_status')}")
    if res.get("shortcut_created"):
        print("[OK] Windows shortcut 'Update Dona.lnk' refreshed with sunny-side-up egg icon.")
    print("\nUpdate complete!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
