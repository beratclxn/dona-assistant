"""Register Dona inside Reachy Mini Control's shared ``apps_venv`` environment.

Reachy Mini Control (both Physical and Simulation modes) discovers installed
apps exclusively from ``<daemon_parent>/apps_venv`` via the
``reachy_mini_apps`` entry point group. On Windows, ``apps_venv`` may not exist
until the first App Store install, or it may be created with ``uv`` without
``pip`` installed. This helper finds (or creates) ``apps_venv``, installs
``dona`` in editable mode, and verifies that the entry point is visible.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _is_windows(system_name: str | None = None) -> bool:
    return (system_name or platform.system()) == "Windows"


def _venv_python(venv_dir: Path, windows: bool | None = None) -> Path:
    win = _is_windows() if windows is None else windows
    return venv_dir / ("Scripts" if win else "bin") / ("python.exe" if win else "python")


def _parent_dir_from_python_exe(exe_path: str | Path, windows: bool | None = None) -> Path | None:
    """Derive the parent directory of a venv using Reachy Mini's own rule."""
    p = Path(exe_path)
    win = _is_windows() if windows is None else windows
    expected = "Scripts" if win else "bin"
    if p.parent.name.lower() == expected.lower():
        return p.parent.parent.parent
    return None


def _has_reachy_mini_package(venv_dir: Path, windows: bool | None = None) -> bool:
    """Return True when ``venv_dir`` contains an installed ``reachy_mini`` package."""
    win = _is_windows() if windows is None else windows
    site_dir = (
        venv_dir / "Lib" / "site-packages"
        if win
        else venv_dir / "lib"
    )
    if win:
        return (site_dir / "reachy_mini").is_dir()
    if site_dir.is_dir():
        for py_dir in site_dir.glob("python*"):
            if (py_dir / "site-packages" / "reachy_mini").is_dir():
                return True
    return False


def _probe_live_daemon_exes(windows: bool | None = None) -> list[Path]:
    """Inspect running processes for an active Reachy Mini daemon Python executable."""
    win = _is_windows() if windows is None else windows
    found: list[Path] = []
    try:
        if win:
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Process | "
                    "Where-Object { $_.CommandLine -match 'reachy_mini' -and $_.ExecutablePath } | "
                    "Select-Object -ExpandProperty ExecutablePath",
                ],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    candidate = line.strip()
                    if candidate and Path(candidate).exists():
                        found.append(Path(candidate))
        else:
            res = subprocess.run(
                ["ps", "-eo", "args"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    if "reachy_mini" in line:
                        first = line.strip().split()[0] if line.strip() else ""
                        if first and "python" in Path(first).name.lower() and Path(first).exists():
                            found.append(Path(first))
    except (OSError, subprocess.SubprocessError):
        pass
    return found


def _known_parent_dirs(windows: bool | None = None, env: dict[str, str] | None = None) -> list[Path]:
    """Return candidate Reachy Mini Control parent directories for the current OS."""
    win = _is_windows() if windows is None else windows
    env_map = os.environ if env is None else env
    candidates: list[Path] = []
    if win:
        for var in ("LOCALAPPDATA", "APPDATA"):
            base = env_map.get(var, "").strip()
            if not base:
                continue
            b = Path(base)
            candidates.extend(
                [
                    b / "com.pollen-robotics.reachy-mini",
                    b / "Reachy Mini Control",
                    b / "Programs" / "Reachy Mini Control",
                    b / "Programs" / "Reachy Mini Control" / "resources",
                ]
            )
        userprofile = env_map.get("USERPROFILE", "").strip()
        if userprofile:
            candidates.append(Path(userprofile) / ".reachy-mini")
    elif platform.system() == "Darwin":
        home = Path.home()
        candidates.extend(
            [
                home / "Library" / "Application Support" / "com.pollen-robotics.reachy-mini",
                home / "Library" / "Application Support" / "Reachy Mini Control",
            ]
        )
    else:
        home = Path.home()
        candidates.extend(
            [
                home / ".local" / "share" / "com.pollen-robotics.reachy-mini",
                Path("/venvs"),
            ]
        )
    return candidates


def _bounded_windows_search(env: dict[str, str] | None = None, max_depth: int = 3) -> list[Path]:
    """Search up to ``max_depth`` inside AppData folders for Reachy/Pollen directories."""
    env_map = os.environ if env is None else env
    hits: list[Path] = []
    roots = [Path(env_map[v]) for v in ("LOCALAPPDATA", "APPDATA") if env_map.get(v, "").strip()]
    for root in roots:
        if not root.is_dir():
            continue
        queue: list[tuple[Path, int]] = [(root, 0)]
        while queue:
            cur, depth = queue.pop(0)
            if depth >= max_depth:
                continue
            try:
                children = list(cur.iterdir())
            except OSError:
                continue
            for child in children:
                if not child.is_dir():
                    continue
                low = child.name.lower()
                if "reachy" in low or "pollen" in low:
                    if (child / "apps_venv").is_dir() or any(
                        (child / d).is_dir() and _has_reachy_mini_package(child / d, windows=True)
                        for d in (".venv", "venv")
                    ):
                        hits.append(child)
                    for sub_name in ("apps_venv", ".venv", "venv"):
                        sub = child / sub_name
                        if sub.is_dir() and sub_name == "apps_venv":
                            hits.append(child)
                    queue.append((child, depth + 1))
                elif low == "programs" and depth == 0:
                    queue.append((child, depth + 1))
    return hits


def _discover_reachy_parent_dirs(
    windows: bool | None = None,
    env: dict[str, str] | None = None,
    extra_roots: list[Path] | None = None,
    include_live_probe: bool = True,
) -> list[Path]:
    """Discover all Reachy Mini Control parent directories that contain apps_venv or a daemon venv."""
    win = _is_windows() if windows is None else windows
    raw_candidates: list[Path] = []

    if extra_roots:
        raw_candidates.extend(extra_roots)

    if include_live_probe:
        for exe in _probe_live_daemon_exes(windows=win):
            parent = _parent_dir_from_python_exe(exe, windows=win)
            if parent is not None:
                raw_candidates.append(parent)

    raw_candidates.extend(_known_parent_dirs(windows=win, env=env))
    if win:
        raw_candidates.extend(_bounded_windows_search(env=env))

    seen: set[Path] = set()
    valid: list[Path] = []
    for cand in raw_candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            resolved = cand
        if resolved in seen or not cand.is_dir():
            continue
        has_apps = _venv_python(cand / "apps_venv", windows=win).exists()
        has_daemon = any(
            _venv_python(cand / d, windows=win).exists() and _has_reachy_mini_package(cand / d, windows=win)
            for d in (".venv", "venv")
        )
        if has_apps or has_daemon:
            seen.add(resolved)
            valid.append(cand)
    return valid


def _find_uv(extra_dirs: list[Path] | None = None) -> str | None:
    """Locate ``uv`` binary on PATH or common Reachy Mini Control locations."""
    uv_bin = shutil.which("uv")
    if uv_bin:
        return uv_bin
    exe_name = "uv.exe" if _is_windows() else "uv"
    search_dirs: list[Path] = list(extra_dirs or [])
    if _is_windows():
        local = os.environ.get("LOCALAPPDATA", "")
        home = os.environ.get("USERPROFILE", "")
        if local:
            search_dirs.extend(
                [
                    Path(local) / "Programs" / "Reachy Mini Control",
                    Path(local) / "com.pollen-robotics.reachy-mini",
                    Path(local) / "uv",
                ]
            )
        if home:
            search_dirs.extend([Path(home) / ".local" / "bin", Path(home) / ".cargo" / "bin"])
    else:
        search_dirs.extend([Path.home() / ".local" / "bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")])

    for d in search_dirs:
        cand = d / exe_name
        if cand.is_file():
            return str(cand)
    return None


def _ensure_apps_venv(parent_dir: Path, uv_bin: str | None) -> Path | None:
    """Ensure ``<parent_dir>/apps_venv`` exists and return its Python executable."""
    apps_venv = parent_dir / "apps_venv"
    apps_py = _venv_python(apps_venv)
    if apps_py.exists():
        return apps_py

    daemon_py: Path | None = None
    for d in (".venv", "venv"):
        cand = _venv_python(parent_dir / d)
        if cand.exists():
            daemon_py = cand
            break
    if daemon_py is None:
        return None

    print(f"[INFO] Creating missing apps_venv at: {apps_venv}")
    if uv_bin:
        res = subprocess.run([uv_bin, "venv", "--python", str(daemon_py), str(apps_venv)], check=False)
        if res.returncode == 0 and apps_py.exists():
            return apps_py

    res = subprocess.run([str(daemon_py), "-m", "venv", str(apps_venv)], check=False)
    if res.returncode == 0 and apps_py.exists():
        return apps_py
    return None


def _install_dona_into_venv(apps_py: Path, project_root: Path, uv_bin: str | None) -> bool:
    """Install ``project_root`` in editable mode into ``apps_py``'s environment."""
    if uv_bin:
        cmd = [uv_bin, "pip", "install", "--python", str(apps_py), "-e", str(project_root)]
        res = subprocess.run(cmd, check=False)
        if res.returncode == 0:
            return True
        print("[WARN] uv pip install failed; falling back to pip...")

    has_pip = subprocess.run(
        [str(apps_py), "-m", "pip", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if has_pip.returncode != 0:
        print(f"[INFO] Bootstrapping pip in {apps_py.parent.parent} ...")
        subprocess.run([str(apps_py), "-m", "ensurepip", "--upgrade"], check=False)

    res = subprocess.run([str(apps_py), "-m", "pip", "install", "-e", str(project_root)], check=False)
    return res.returncode == 0


def verify_dona_entry_point(python_exe: Path) -> bool:
    """Verify ``dona`` is registered under the ``reachy_mini_apps`` entry point group."""
    try:
        res = subprocess.run(
            [
                str(python_exe),
                "-c",
                "from importlib.metadata import entry_points; "
                "eps = entry_points(group='reachy_mini_apps'); "
                "print('\\n'.join(ep.name for ep in eps))",
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode != 0:
            return False
        names = [line.strip().lower() for line in res.stdout.splitlines() if line.strip()]
        return "dona" in names
    except (OSError, subprocess.SubprocessError):
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Register Dona inside Reachy Mini Control's shared apps_venv."
    )
    parser.add_argument(
        "--apps-venv",
        type=Path,
        default=None,
        help="Optional explicit path to Reachy Mini Control's apps_venv directory.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Only inspect discovered environments without installing.",
    )
    args = parser.parse_args(argv)

    extra_roots: list[Path] = []
    if args.apps_venv is not None:
        p = args.apps_venv
        extra_roots.append(p.parent if p.name == "apps_venv" else p)

    parent_dirs = _discover_reachy_parent_dirs(
        extra_roots=extra_roots or None,
        include_live_probe=args.apps_venv is None,
    )

    if not parent_dirs:
        print("[WARN] Could not find any Reachy Mini Control installation (apps_venv or daemon .venv).")
        print("       1. Open Reachy Mini Control once (Simulation or Physical mode).")
        print("       2. Close or keep it open, then run Register-Reachy-App.bat (Windows)")
        print("          or pass --apps-venv <PATH>.")
        return 1

    success_count = 0
    for parent in parent_dirs:
        print(f"[INFO] Found Reachy Mini Control directory: {parent}")
        if args.check:
            py = _venv_python(parent / "apps_venv")
            registered = py.exists() and verify_dona_entry_point(py)
            print(f"       apps_venv={parent / 'apps_venv'} | registered={registered}")
            if registered:
                success_count += 1
            continue

        uv_bin = _find_uv(extra_dirs=[parent])
        apps_py = _ensure_apps_venv(parent, uv_bin=uv_bin)
        if apps_py is None:
            print(f"[ERROR] Failed to locate or create apps_venv under {parent}")
            continue

        if not _install_dona_into_venv(apps_py, PROJECT_ROOT, uv_bin=uv_bin):
            print(f"[ERROR] Failed to install Dona into {apps_py}")
            continue

        if verify_dona_entry_point(apps_py):
            print(f"[OK] Dona registered and verified in: {parent / 'apps_venv'}")
            success_count += 1
        else:
            print(f"[ERROR] Installed Dona, but entry point 'dona' was not found in {apps_py}")

    return 0 if success_count > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
