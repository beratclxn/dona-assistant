"""Native desktop installer GUI for updating Dona from GitHub branches and forks."""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from dona.updater import (
    PROJECT_ROOT,
    add_remote_fork,
    discover_github_forks,
    get_repo_status,
    list_remote_branches,
    list_remotes,
    normalize_remote_url,
    parse_github_owner_repo,
    remove_remote_fork,
    switch_and_update_branch,
)


def _format_remote_label(name: str, url: str) -> str:
    """Return a readable display label for a configured Git remote."""
    owner_repo = parse_github_owner_repo(url)
    if owner_repo:
        return f"{name} ({owner_repo})"
    return name


def build_source_choices(
    remotes: list[dict[str, str]],
    discovered_forks: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build ordered, deduplicated source entries for the installer source picker.

    Order:
    1. All fetched remotes (`__all__`)
    2. `origin` remote (if configured)
    3. Other configured remotes sorted alphabetically by name
    4. Public GitHub forks discovered via API that are not yet configured
    """
    choices: list[dict[str, Any]] = [
        {
            "key": "__all__",
            "label": "All Sources (Show All Fetched Branches)",
            "kind": "all",
            "remote": "",
            "url": "",
            "added": True,
        }
    ]

    seen_remote_names: set[str] = set()
    seen_urls: set[str] = set()

    ordered_remotes = sorted(
        remotes or [],
        key=lambda item: (0 if item.get("name") == "origin" else 1, str(item.get("name", "")).lower()),
    )

    for remote in ordered_remotes:
        name = str(remote.get("name", "")).strip()
        url = str(remote.get("url", "")).strip()
        if not name or name in seen_remote_names:
            continue
        seen_remote_names.add(name)
        norm_url = normalize_remote_url(url)
        if norm_url:
            seen_urls.add(norm_url)
        choices.append(
            {
                "key": f"remote:{name}",
                "label": _format_remote_label(name, url),
                "kind": "origin" if name == "origin" else "remote",
                "remote": name,
                "url": url,
                "added": True,
            }
        )

    for fork in discovered_forks or []:
        clone_url = str(fork.get("clone_url", "")).strip()
        full_name = str(fork.get("full_name", "")).strip()
        owner = str(fork.get("owner", "")).strip()
        remote_name = str(fork.get("remote_name") or (f"fork-{owner.lower()}" if owner else "")).strip()
        norm_url = normalize_remote_url(clone_url)

        if fork.get("added"):
            continue
        if norm_url and norm_url in seen_urls:
            continue
        if remote_name and remote_name in seen_remote_names:
            continue
        if not clone_url and not full_name:
            continue

        if norm_url:
            seen_urls.add(norm_url)
        if remote_name:
            seen_remote_names.add(remote_name)

        label_repo = full_name or owner or clone_url
        choices.append(
            {
                "key": f"fork:{label_repo}",
                "label": f"{label_repo} [GitHub fork - not added yet]",
                "kind": "discovered_fork",
                "remote": remote_name,
                "url": clone_url,
                "full_name": full_name,
                "default_branch": str(fork.get("default_branch", "main")).strip() or "main",
                "added": False,
            }
        )

    return choices


class UpdaterInstallerApp:
    """Native tkinter/ttk installer window for Update Dona."""

    def __init__(self, root: tk.Tk, project_root: Path = PROJECT_ROOT) -> None:
        self.root = root
        self.project_root = Path(project_root)

        self.root.title("Update Dona - Installer")
        self.root.geometry("860x680")
        self.root.minsize(740, 580)

        self._icon_photo: tk.PhotoImage | None = None
        self._header_photo: tk.PhotoImage | None = None
        self._busy = False

        self._remotes: list[dict[str, str]] = []
        self._discovered_forks: list[dict[str, Any]] = []
        self._source_choices: list[dict[str, Any]] = build_source_choices([], [])
        self._all_branches: list[dict[str, Any]] = []
        self._visible_branches: list[dict[str, Any]] = []

        self.source_var = tk.StringVar(value=self._source_choices[0]["label"])
        self.fork_url_var = tk.StringVar()
        self.sync_deps_var = tk.BooleanVar(value=True)
        self.register_reachy_var = tk.BooleanVar(value=True)
        self.header_status_var = tk.StringVar(value="Loading repository status...")
        self.dirty_status_var = tk.StringVar(value="Checking working tree...")
        self.selection_summary_var = tk.StringVar(value="Select a remote/fork and branch to install.")

        self._load_icons()
        self._build_ui()
        self.root.after(80, self.refresh_all)

    def _load_icons(self) -> None:
        png_path = self.project_root / "assets" / "icons" / "sunny_egg.png"
        if not png_path.exists():
            return
        try:
            photo = tk.PhotoImage(file=str(png_path))
            self._icon_photo = photo
            self.root.iconphoto(True, photo)
            self._header_photo = photo.subsample(10, 10)
        except tk.TclError:
            self._icon_photo = None
            self._header_photo = None

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=14)
        outer.pack(fill=tk.BOTH, expand=True)

        # Header
        header = ttk.Frame(outer)
        header.pack(fill=tk.X, pady=(0, 10))
        if self._header_photo is not None:
            ttk.Label(header, image=self._header_photo).pack(side=tk.LEFT, padx=(0, 12))

        title_col = ttk.Frame(header)
        title_col.pack(side=tk.LEFT, fill=tk.X, expand=True)
        ttk.Label(
            title_col,
            text="Update Dona",
            font=("TkDefaultFont", 16, "bold"),
        ).pack(anchor=tk.W)
        ttk.Label(
            title_col,
            textvariable=self.header_status_var,
        ).pack(anchor=tk.W, pady=(2, 0))

        self.refresh_btn = ttk.Button(header, text="Refresh", command=self.refresh_all)
        self.refresh_btn.pack(side=tk.RIGHT, anchor=tk.N)

        # Step 1: Source (Origin / Forks)
        step1 = ttk.LabelFrame(outer, text="Step 1: Choose GitHub Source or Fork", padding=10)
        step1.pack(fill=tk.X, pady=(0, 10))

        source_row = ttk.Frame(step1)
        source_row.pack(fill=tk.X)
        ttk.Label(source_row, text="Source:").pack(side=tk.LEFT, padx=(0, 8))
        self.source_combo = ttk.Combobox(
            source_row,
            textvariable=self.source_var,
            state="readonly",
            values=[item["label"] for item in self._source_choices],
        )
        self.source_combo.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.source_combo.bind("<<ComboboxSelected>>", self._on_source_selected)

        self.add_selected_fork_btn = ttk.Button(
            source_row,
            text="Add Selected Fork",
            command=self._on_add_selected_fork,
            state=tk.DISABLED,
        )
        self.add_selected_fork_btn.pack(side=tk.LEFT, padx=(0, 6))

        self.remove_fork_btn = ttk.Button(
            source_row,
            text="Remove Fork",
            command=self._on_remove_selected_fork,
            state=tk.DISABLED,
        )
        self.remove_fork_btn.pack(side=tk.LEFT)

        custom_row = ttk.Frame(step1)
        custom_row.pack(fill=tk.X, pady=(8, 0))
        ttk.Label(custom_row, text="Custom Fork URL:").pack(side=tk.LEFT, padx=(0, 8))
        self.fork_url_entry = ttk.Entry(custom_row, textvariable=self.fork_url_var)
        self.fork_url_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        self.fork_url_entry.bind("<Return>", lambda _event: self._on_add_custom_fork())
        self.add_custom_fork_btn = ttk.Button(
            custom_row,
            text="Add Fork URL",
            command=self._on_add_custom_fork,
        )
        self.add_custom_fork_btn.pack(side=tk.LEFT)

        # Step 2: Branch selector table
        step2 = ttk.LabelFrame(outer, text="Step 2: Select Branch to Install", padding=10)
        step2.pack(fill=tk.BOTH, expand=True, pady=(0, 10))

        tree_wrap = ttk.Frame(step2)
        tree_wrap.pack(fill=tk.BOTH, expand=True)

        columns = ("source", "branch", "commit", "updated", "message")
        self.branch_tree = ttk.Treeview(
            tree_wrap,
            columns=columns,
            show="headings",
            selectmode="browse",
            height=9,
        )
        self.branch_tree.heading("source", text="Source")
        self.branch_tree.heading("branch", text="Branch")
        self.branch_tree.heading("commit", text="Commit")
        self.branch_tree.heading("updated", text="Updated")
        self.branch_tree.heading("message", text="Latest Commit Message")

        self.branch_tree.column("source", width=110, stretch=False)
        self.branch_tree.column("branch", width=140, stretch=False)
        self.branch_tree.column("commit", width=85, stretch=False)
        self.branch_tree.column("updated", width=120, stretch=False)
        self.branch_tree.column("message", width=330, stretch=True)

        tree_scroll = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.branch_tree.yview)
        self.branch_tree.configure(yscrollcommand=tree_scroll.set)
        self.branch_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.branch_tree.bind("<<TreeviewSelect>>", self._on_branch_selected)
        self.branch_tree.bind("<Double-1>", lambda _event: self._on_update_clicked())

        ttk.Label(
            step2,
            textvariable=self.selection_summary_var,
        ).pack(anchor=tk.W, pady=(6, 0))

        # Step 3: Options & Progress Log
        step3 = ttk.LabelFrame(outer, text="Step 3: Install Options & Log", padding=10)
        step3.pack(fill=tk.BOTH, expand=False, pady=(0, 10))

        opts_row = ttk.Frame(step3)
        opts_row.pack(fill=tk.X, pady=(0, 6))
        self.sync_deps_chk = ttk.Checkbutton(
            opts_row,
            text="Sync .venv Python dependencies",
            variable=self.sync_deps_var,
        )
        self.sync_deps_chk.pack(side=tk.LEFT, padx=(0, 16))
        self.register_reachy_chk = ttk.Checkbutton(
            opts_row,
            text="Re-register Reachy Mini Control app",
            variable=self.register_reachy_var,
        )
        self.register_reachy_chk.pack(side=tk.LEFT)

        self.progress = ttk.Progressbar(step3, mode="determinate", maximum=100, value=0)
        self.progress.pack(fill=tk.X, pady=(0, 8))

        log_wrap = ttk.Frame(step3)
        log_wrap.pack(fill=tk.X)
        self.log_text = tk.Text(log_wrap, height=7, wrap=tk.WORD, state=tk.DISABLED)
        log_scroll = ttk.Scrollbar(log_wrap, orient=tk.VERTICAL, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.X, expand=True)
        log_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        # Footer
        footer = ttk.Frame(outer)
        footer.pack(fill=tk.X)
        ttk.Label(footer, textvariable=self.dirty_status_var).pack(side=tk.LEFT)

        self.update_btn = ttk.Button(footer, text="Update Now", command=self._on_update_clicked)
        self.update_btn.pack(side=tk.RIGHT)
        self.close_btn = ttk.Button(footer, text="Close", command=self.root.destroy)
        self.close_btn.pack(side=tk.RIGHT, padx=(0, 8))

    def _safe_after(self, callback, *args) -> None:
        try:
            self.root.after(0, lambda: callback(*args))
        except tk.TclError:
            pass

    def _append_log(self, message: str) -> None:
        try:
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, message.rstrip() + "\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)
        except tk.TclError:
            pass

    def _set_busy(self, busy: bool, status_text: str | None = None) -> None:
        self._busy = busy
        state = tk.DISABLED if busy else tk.NORMAL
        self.refresh_btn.configure(state=state)
        self.source_combo.configure(state=tk.DISABLED if busy else "readonly")
        self.fork_url_entry.configure(state=state)
        self.add_custom_fork_btn.configure(state=state)
        self.sync_deps_chk.configure(state=state)
        self.register_reachy_chk.configure(state=state)
        self.update_btn.configure(state=state)

        if busy:
            self.add_selected_fork_btn.configure(state=tk.DISABLED)
            self.remove_fork_btn.configure(state=tk.DISABLED)
            self.progress.configure(mode="indeterminate")
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=0)
            self._update_fork_action_buttons()

        if status_text:
            self.selection_summary_var.set(status_text)

    def _selected_source(self) -> dict[str, Any]:
        selected_label = self.source_var.get()
        for choice in self._source_choices:
            if choice["label"] == selected_label:
                return choice
        return self._source_choices[0]

    def _update_fork_action_buttons(self) -> None:
        choice = self._selected_source()
        kind = choice.get("kind")
        if kind == "discovered_fork" and not choice.get("added"):
            self.add_selected_fork_btn.configure(state=tk.NORMAL)
        else:
            self.add_selected_fork_btn.configure(state=tk.DISABLED)

        if kind == "remote" and choice.get("remote") not in {"", "origin"}:
            self.remove_fork_btn.configure(state=tk.NORMAL)
        else:
            self.remove_fork_btn.configure(state=tk.DISABLED)

    def _run_background(self, description: str, worker_fn, done_fn) -> None:
        if self._busy:
            return
        self._set_busy(True, description)
        self._append_log(f"> {description}")

        def _runner() -> None:
            try:
                result = worker_fn()
            except Exception as exc:  # pragma: no cover - defensive GUI boundary
                result = {"ok": False, "error": str(exc)}
            self._safe_after(done_fn, result)

        threading.Thread(target=_runner, daemon=True).start()

    def refresh_all(self, select_remote: str | None = None) -> None:
        """Fetch remotes, public GitHub forks, and branches in the background."""
        def _worker() -> dict[str, Any]:
            status = get_repo_status(self.project_root)
            remotes = list_remotes(self.project_root)
            branches_res = list_remote_branches(self.project_root, fetch=True)
            forks_res = discover_github_forks(self.project_root)
            return {
                "ok": branches_res.get("ok", False),
                "status": branches_res.get("status") or status,
                "remotes": remotes,
                "branches": branches_res.get("branches", []),
                "fetch_warning": branches_res.get("fetch_warning"),
                "forks": forks_res.get("forks", []) if forks_res.get("ok") else [],
                "forks_error": None if forks_res.get("ok") else forks_res.get("error"),
                "error": branches_res.get("error"),
                "select_remote": select_remote,
            }

        self._run_background("Refreshing remotes, public GitHub forks, and branches...", _worker, self._on_refreshed)

    def _on_refreshed(self, payload: dict[str, Any]) -> None:
        status = payload.get("status") or {}
        branch_name = status.get("branch") or "HEAD"
        commit_hash = status.get("commit") or "unknown"
        tracking = status.get("tracking") or "no upstream"
        self.header_status_var.set(
            f"Current: {branch_name} ({commit_hash}, {tracking}) | {self.project_root}"
        )

        if status.get("dirty"):
            self.dirty_status_var.set("Local modifications detected (will auto-stash on update).")
        else:
            self.dirty_status_var.set("Working tree clean.")

        if payload.get("fetch_warning"):
            self._append_log(f"[WARN] Fetch warning: {payload['fetch_warning']}")
        if payload.get("forks_error"):
            self._append_log(f"[INFO] Fork discovery skipped: {payload['forks_error']}")
        if payload.get("error"):
            self._append_log(f"[ERROR] {payload['error']}")

        self._remotes = payload.get("remotes") or []
        self._discovered_forks = payload.get("forks") or []
        self._all_branches = payload.get("branches") or []

        previous_key = self._selected_source().get("key")
        self._source_choices = build_source_choices(self._remotes, self._discovered_forks)
        labels = [item["label"] for item in self._source_choices]
        self.source_combo.configure(values=labels)

        target_label = self._source_choices[0]["label"]
        target_remote = payload.get("select_remote")
        if target_remote:
            for item in self._source_choices:
                if item.get("remote") == target_remote:
                    target_label = item["label"]
                    break
        elif previous_key:
            for item in self._source_choices:
                if item.get("key") == previous_key:
                    target_label = item["label"]
                    break
        self.source_var.set(target_label)

        self._set_busy(False)
        self._populate_branches()
        self._append_log(
            f"Loaded {len(self._all_branches)} branch(es) across {len(self._remotes)} remote(s) "
            f"and {len(self._discovered_forks)} GitHub fork(s)."
        )

    def _on_source_selected(self, _event=None) -> None:
        self._update_fork_action_buttons()
        choice = self._selected_source()
        if choice.get("kind") == "discovered_fork" and not choice.get("added"):
            self._on_add_selected_fork()
            return
        self._populate_branches()

    def _populate_branches(self) -> None:
        for row_id in self.branch_tree.get_children():
            self.branch_tree.delete(row_id)

        choice = self._selected_source()
        filter_remote = choice.get("remote") if choice.get("kind") != "all" else ""

        visible: list[dict[str, Any]] = []
        for item in self._all_branches:
            if filter_remote and item.get("remote") != filter_remote:
                continue
            visible.append(item)
        self._visible_branches = visible

        default_iid: str | None = None
        for idx, item in enumerate(visible):
            iid = str(idx)
            branch_display = item.get("branch", "")
            if item.get("is_current"):
                branch_display = f"{branch_display} (current)"
                default_iid = iid
            elif default_iid is None:
                default_iid = iid

            self.branch_tree.insert(
                "",
                tk.END,
                iid=iid,
                values=(
                    item.get("remote", ""),
                    branch_display,
                    item.get("commit", ""),
                    item.get("date_relative", ""),
                    item.get("subject", ""),
                ),
            )

        if default_iid is not None:
            self.branch_tree.selection_set(default_iid)
            self.branch_tree.focus(default_iid)
            self._on_branch_selected()
        else:
            if choice.get("kind") == "discovered_fork" and not choice.get("added"):
                self.selection_summary_var.set("Click 'Add Selected Fork' to fetch branches from this fork.")
            else:
                self.selection_summary_var.set("No branches found for this source.")

    def _selected_branch_item(self) -> dict[str, Any] | None:
        selection = self.branch_tree.selection()
        if not selection:
            return None
        try:
            idx = int(selection[0])
        except ValueError:
            return None
        if 0 <= idx < len(self._visible_branches):
            return self._visible_branches[idx]
        return None

    def _on_branch_selected(self, _event=None) -> None:
        item = self._selected_branch_item()
        if not item:
            return
        self.selection_summary_var.set(
            f"Ready to install {item.get('remote')}/{item.get('branch')} ({item.get('commit')})."
        )

    def _on_add_selected_fork(self) -> None:
        choice = self._selected_source()
        if choice.get("kind") != "discovered_fork" or choice.get("added"):
            return
        self._add_fork_and_refresh(choice["url"], choice.get("remote") or None)

    def _on_add_custom_fork(self) -> None:
        url = self.fork_url_var.get().strip()
        if not url:
            messagebox.showwarning("Missing Fork URL", "Enter a GitHub repository URL or owner/repo.")
            return
        self._add_fork_and_refresh(url, None)

    def _add_fork_and_refresh(self, url: str, name: str | None) -> None:
        def _worker() -> dict[str, Any]:
            res = add_remote_fork(self.project_root, url=url, name=name)
            if not res.get("ok"):
                return res
            status = get_repo_status(self.project_root)
            remotes = list_remotes(self.project_root)
            branches_res = list_remote_branches(self.project_root, fetch=False)
            forks_res = discover_github_forks(self.project_root)
            return {
                "ok": True,
                "added_remote": res.get("remote"),
                "status": branches_res.get("status") or status,
                "remotes": remotes,
                "branches": branches_res.get("branches", []),
                "forks": forks_res.get("forks", []) if forks_res.get("ok") else self._discovered_forks,
                "select_remote": res.get("remote"),
            }

        self._run_background(f"Adding and fetching fork '{url}'...", _worker, self._on_fork_added)

    def _on_fork_added(self, payload: dict[str, Any]) -> None:
        if not payload.get("ok"):
            self._set_busy(False)
            err = payload.get("error") or "Failed to add fork."
            self._append_log(f"[ERROR] {err}")
            messagebox.showerror("Add Fork Failed", err)
            return
        self.fork_url_var.set("")
        self._append_log(f"[OK] Added and fetched remote '{payload.get('added_remote')}'.")
        self._on_refreshed(payload)

    def _on_remove_selected_fork(self) -> None:
        choice = self._selected_source()
        remote_name = choice.get("remote") or ""
        if not remote_name or remote_name == "origin":
            return
        if not messagebox.askyesno(
            "Remove Fork Remote",
            f"Remove git remote '{remote_name}' from local repository configuration?",
        ):
            return

        def _worker() -> dict[str, Any]:
            res = remove_remote_fork(self.project_root, name=remote_name)
            if not res.get("ok"):
                return res
            status = get_repo_status(self.project_root)
            remotes = list_remotes(self.project_root)
            branches_res = list_remote_branches(self.project_root, fetch=False)
            forks_res = discover_github_forks(self.project_root)
            return {
                "ok": True,
                "removed_remote": remote_name,
                "status": branches_res.get("status") or status,
                "remotes": remotes,
                "branches": branches_res.get("branches", []),
                "forks": forks_res.get("forks", []) if forks_res.get("ok") else self._discovered_forks,
                "select_remote": "origin",
            }

        self._run_background(f"Removing fork remote '{remote_name}'...", _worker, self._on_fork_removed)

    def _on_fork_removed(self, payload: dict[str, Any]) -> None:
        if not payload.get("ok"):
            self._set_busy(False)
            err = payload.get("error") or "Failed to remove fork."
            self._append_log(f"[ERROR] {err}")
            messagebox.showerror("Remove Fork Failed", err)
            return
        self._append_log(f"[OK] Removed remote '{payload.get('removed_remote')}'.")
        self._on_refreshed(payload)

    def _on_update_clicked(self) -> None:
        choice = self._selected_source()
        if choice.get("kind") == "discovered_fork" and not choice.get("added"):
            messagebox.showinfo(
                "Fork Not Added Yet",
                "Add the selected GitHub fork first to load and install its branches.",
            )
            return

        item = self._selected_branch_item()
        if not item:
            messagebox.showwarning("No Branch Selected", "Select a branch in Step 2 first.")
            return

        self._start_update(
            remote=str(item.get("remote", "origin")),
            branch=str(item.get("branch", "main")),
            force_reset=False,
        )

    def _start_update(self, *, remote: str, branch: str, force_reset: bool) -> None:
        sync_deps = bool(self.sync_deps_var.get())
        register_reachy = bool(self.register_reachy_var.get())

        def _worker() -> dict[str, Any]:
            res = switch_and_update_branch(
                self.project_root,
                remote=remote,
                branch=branch,
                sync_deps=sync_deps,
                register_reachy=register_reachy,
                force_reset=force_reset,
            )
            res["target_remote"] = remote
            res["target_branch"] = branch
            return res

        action_label = "Resetting and updating" if force_reset else "Updating"
        self._run_background(
            f"{action_label} Dona from {remote}/{branch}...",
            _worker,
            self._on_update_finished,
        )

    def _on_update_finished(self, payload: dict[str, Any]) -> None:
        self._set_busy(False)
        remote = payload.get("target_remote", "origin")
        branch = payload.get("target_branch", "main")

        if payload.get("diverged"):
            msg = payload.get("error") or f"Local branch diverged from {remote}/{branch}."
            self._append_log(f"[WARN] {msg}")
            if messagebox.askyesno(
                "Branch Diverged",
                f"{msg}\n\nReset local branch '{branch}' to match {remote}/{branch}?",
            ):
                self._start_update(remote=remote, branch=branch, force_reset=True)
            return

        if not payload.get("ok"):
            err = payload.get("error") or "Update failed."
            self._append_log(f"[ERROR] {err}")
            messagebox.showerror("Update Failed", err)
            return

        before = payload.get("before_commit") or "?"
        after = payload.get("after_commit") or "?"
        self._append_log(f"[OK] Checked out {remote}/{branch}: {before} -> {after}")
        if payload.get("stashed"):
            self._append_log(f"[INFO] Local edits saved in git stash ({payload.get('stash_label')}).")
        for line in payload.get("commits") or []:
            self._append_log(f"  * {line}")
        if payload.get("deps_status"):
            self._append_log(f"[DEPS] {payload['deps_status']}")
        if payload.get("reachy_status"):
            self._append_log(f"[REACHY] {payload['reachy_status']}")

        self.progress.configure(mode="determinate", value=100)
        summary = (
            f"Updated from {remote}/{branch} ({before} -> {after})."
            if payload.get("updated")
            else f"Already up to date on {remote}/{branch} ({after})."
        )
        self.selection_summary_var.set(summary)
        self.refresh_all(select_remote=remote)
        messagebox.showinfo("Update Complete", summary)


def run_updater_gui(project_root: Path = PROJECT_ROOT) -> int:
    """Launch the native tkinter Update Dona desktop installer window."""
    root = tk.Tk()
    UpdaterInstallerApp(root, project_root=project_root)
    root.mainloop()
    return 0
