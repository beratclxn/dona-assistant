"""Zero-dependency local web interface for Update Dona (multi-branch & fork switcher)."""

from __future__ import annotations

from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlparse
import webbrowser

from dona.updater import (
    PROJECT_ROOT,
    add_remote_fork,
    discover_github_forks,
    list_remote_branches,
    remove_remote_fork,
    switch_and_update_branch,
)

_UPDATER_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Update Dona — Branch &amp; Fork Manager</title>
  <link rel="icon" type="image/png" href="/icon.png" />
  <style>
    :root {
      --burgundy: #5C0A24;
      --burgundy-dark: #430619;
      --blush: #FBE8EA;
      --ivory: #FFFDFC;
      --ink: #241318;
      --muted: #765860;
      --border: #E7CCD0;
      --sage: #1E7E52;
      --sage-bg: #E5F6EE;
      --amber: #B26A00;
      --amber-bg: #FFF3DC;
      --red: #B42318;
      --red-bg: #FEE4E2;
      --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      --serif: Georgia, "Times New Roman", serif;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { font-family: var(--sans); background: var(--blush); color: var(--ink); min-height: 100vh; }
    header {
      background: var(--burgundy); color: #FBE8EA; padding: 14px 26px;
      display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px;
      border-bottom: 3px solid var(--burgundy-dark);
    }
    .brand { display: flex; align-items: center; gap: 12px; }
    .egg-icon { width: 42px; height: 42px; border-radius: 10px; background: rgba(255,255,255,0.12); padding: 3px; object-fit: contain; }
    .brand h1 { font-family: var(--serif); font-style: italic; font-size: 1.7rem; font-weight: 600; }
    .brand .sub { font-size: 0.82rem; opacity: 0.86; }
    .header-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
    .pill {
      padding: 5px 11px; border-radius: 999px; font-size: 0.76rem; font-weight: 600;
      background: rgba(255,255,255,0.15); color: #FFFDFC; font-family: var(--mono);
    }
    main { max-width: 1120px; margin: 0 auto; padding: 20px 22px 44px; display: flex; flex-direction: column; gap: 16px; }
    .grid-2 { display: grid; grid-template-columns: 1.55fr 1fr; gap: 16px; }
    @media (max-width: 900px) { .grid-2 { grid-template-columns: 1fr; } }
    .card {
      background: var(--ivory); border: 1px solid var(--border); border-radius: 14px;
      padding: 16px 18px; box-shadow: 0 2px 6px rgba(92,10,36,0.05);
    }
    .card-title {
      font-size: 0.75rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em;
      color: var(--muted); margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;
    }
    .badge {
      display: inline-block; padding: 2px 8px; border-radius: 999px;
      font-size: 0.7rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em;
    }
    .badge-ok { background: var(--sage-bg); color: var(--sage); }
    .badge-warn { background: var(--amber-bg); color: var(--amber); }
    .badge-danger { background: var(--red-bg); color: var(--red); }
    .badge-neutral { background: #F2E3E5; color: var(--burgundy); }
    button {
      cursor: pointer; border: 1px solid var(--border); background: #FFF7F8; color: var(--burgundy);
      font-weight: 600; font-size: 0.8rem; padding: 7px 12px; border-radius: 8px;
      transition: background 0.15s;
    }
    button:hover:not(:disabled) { background: #F7D8DD; }
    button:disabled { opacity: 0.55; cursor: wait; }
    button.primary { background: var(--burgundy); color: #FFFDFC; border-color: var(--burgundy); }
    button.primary:hover:not(:disabled) { background: var(--burgundy-dark); }
    button.danger { background: var(--red-bg); color: var(--red); border-color: #F9B4AE; }
    input[type="text"] {
      width: 100%; border: 1px solid var(--border); border-radius: 8px;
      padding: 7px 10px; font-size: 0.84rem; background: #FFF; color: var(--ink);
    }
    .options-bar {
      display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 12px;
    }
    .checks { display: flex; align-items: center; flex-wrap: wrap; gap: 16px; font-size: 0.84rem; }
    .checks label { display: inline-flex; align-items: center; gap: 6px; cursor: pointer; }
    .branch-list { display: flex; flex-direction: column; gap: 8px; max-height: 460px; overflow-y: auto; margin-top: 8px; }
    .branch-row {
      display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
      padding: 10px 12px; border: 1px solid var(--border); border-radius: 10px; background: #FFF9FA;
    }
    .branch-row.current { border-color: var(--sage); background: #F3FBF7; }
    .branch-main { display: flex; flex-direction: column; gap: 3px; min-width: 0; flex: 1; }
    .branch-top { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; font-weight: 700; font-size: 0.9rem; }
    .branch-meta { font-family: var(--mono); font-size: 0.74rem; color: var(--muted); word-break: break-word; }
    .remote-list { display: flex; flex-direction: column; gap: 6px; margin-top: 10px; }
    .remote-row {
      display: flex; align-items: center; justify-content: space-between; gap: 8px;
      padding: 7px 9px; border: 1px solid var(--border); border-radius: 8px; background: #FFF9FA; font-size: 0.8rem;
    }
    .remote-url { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); word-break: break-all; }
    .log-box {
      font-family: var(--mono); font-size: 0.76rem; line-height: 1.45;
      background: #1E1015; color: #FBE8EA; border-radius: 10px;
      padding: 10px 12px; min-height: 150px; max-height: 240px; overflow-y: auto; white-space: pre-wrap;
    }
    .warn-banner {
      display: none; padding: 9px 12px; border-radius: 8px; background: var(--amber-bg);
      color: var(--amber); font-size: 0.8rem; font-family: var(--mono); margin-bottom: 8px;
    }
    .filter-pills { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
    button.filter-pill { padding: 4px 10px; border-radius: 999px; font-size: 0.74rem; }
    button.filter-pill.active { background: var(--burgundy); color: #FFFDFC; border-color: var(--burgundy); }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <img class="egg-icon" src="/icon.png" alt="Sunny-side-up egg icon" />
      <div>
        <h1>Update Dona</h1>
        <div class="sub">Switch branches, pull teammates' forks &amp; keep .venv synced</div>
      </div>
    </div>
    <div class="header-actions">
      <span class="pill" id="pill-current">Branch: loading…</span>
      <button onclick="refreshBranches(true)">Refresh All</button>
      <button class="danger" onclick="closeUpdater()">Close Updater</button>
    </div>
  </header>

  <main>
    <div class="card options-bar">
      <div class="checks">
        <label><input type="checkbox" id="opt-deps" checked /> Sync .venv dependencies</label>
        <label><input type="checkbox" id="opt-reachy" checked /> Re-register Reachy Mini Control App</label>
      </div>
      <span id="badge-dirty" class="badge badge-neutral">Checking repo…</span>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title">
          Available Branches (Origin &amp; Forks)
          <span id="branch-count" class="badge badge-neutral">0</span>
        </div>
        <div id="fetch-warn" class="warn-banner"></div>
        <div id="remote-filter-pills" class="filter-pills"></div>
        <input type="text" id="branch-filter" placeholder="Filter by branch, user, or commit message…" oninput="renderBranches()" />
        <div class="branch-list" id="branch-list">
          <div class="branch-meta">Fetching branches from GitHub…</div>
        </div>
      </div>

      <div style="display:flex; flex-direction:column; gap:16px;">
        <div class="card">
          <div class="card-title">
            GitHub Forks
            <button type="button" onclick="refreshForks()" style="padding:3px 9px; font-size:0.74rem;">Discover Forks</button>
          </div>
          <div id="discovered-forks-list" class="remote-list" style="margin-top:0; margin-bottom:10px; max-height:190px; overflow-y:auto;">
            <div class="branch-meta">Checking GitHub for public forks…</div>
          </div>

          <div class="card-title" style="margin-top:10px; padding-top:10px; border-top:1px dashed var(--border);">Add Fork Manually (URL or username/repo)</div>
          <form onsubmit="addFork(event)" style="display:flex; flex-direction:column; gap:8px;">
            <input type="text" id="fork-url" placeholder="e.g. alice/dona-assistant or https://github.com/alice/dona-assistant" required />
            <div style="display:flex; gap:8px;">
              <input type="text" id="fork-name" placeholder="Nickname (optional, e.g. alice)" />
              <button type="submit" id="btn-add-fork" class="primary" style="white-space:nowrap;">Add &amp; Fetch</button>
            </div>
          </form>
          <div class="remote-list" id="remote-list"></div>
        </div>

        <div class="card">
          <div class="card-title">
            Updater Output
            <span id="badge-op" class="badge badge-neutral">Ready</span>
          </div>
          <div class="log-box" id="log-box">Ready. Pick any branch on the left or add a teammate's fork above.</div>
        </div>
      </div>
    </div>
  </main>

  <script>
    let _branches = [];
    let _status = {};
    let _discoveredForks = [];
    let _remoteFilter = "all";

    function esc(s) {
      return String(s ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;");
    }

    function appendLog(text) {
      const box = document.getElementById("log-box");
      const ts = new Date().toLocaleTimeString();
      box.textContent += `\\n[${ts}] ${text}`;
      box.scrollTop = box.scrollHeight;
    }

    function setBusy(label) {
      const b = document.getElementById("badge-op");
      b.className = label ? "badge badge-warn" : "badge badge-ok";
      b.textContent = label || "Done";
    }

    async function apiGet(url) {
      const res = await fetch(url);
      return await res.json();
    }

    async function apiPost(url, body = {}) {
      const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      return await res.json();
    }

    function applyStatus(status) {
      _status = status || {};
      const pill = document.getElementById("pill-current");
      if (_status.is_git) {
        pill.textContent = `${_status.current_branch || "detached"} @ ${_status.current_commit || "?"}`;
      } else {
        pill.textContent = "Not a git clone";
      }

      const dirty = document.getElementById("badge-dirty");
      if (_status.dirty) {
        dirty.className = "badge badge-warn";
        dirty.textContent = `${(_status.dirty_files || []).length} local edit(s) — auto-stashes`;
      } else {
        dirty.className = "badge badge-ok";
        dirty.textContent = "Clean working tree";
      }

      const rEl = document.getElementById("remote-list");
      const remotes = _status.remotes || [];
      rEl.innerHTML = remotes.map(r => `
        <div class="remote-row">
          <div style="min-width:0;">
            <div><strong>${esc(r.name)}</strong></div>
            <div class="remote-url">${esc(r.url)}</div>
          </div>
          ${r.name === "origin"
            ? '<span class="badge badge-neutral">Default</span>'
            : `<button class="danger" onclick="removeFork('${esc(r.name)}')">Remove</button>`}
        </div>
      `).join("");

      const pillsEl = document.getElementById("remote-filter-pills");
      if (pillsEl) {
        const names = ["all", ...remotes.map(r => r.name)];
        if (_remoteFilter !== "all" && !names.includes(_remoteFilter)) _remoteFilter = "all";
        pillsEl.innerHTML = names.map(n => `
          <button type="button" class="filter-pill ${_remoteFilter === n ? "active" : ""}" onclick="setRemoteFilter('${esc(n)}')">
            ${n === "all" ? "All Remotes" : esc(n)}
          </button>
        `).join("");
      }
    }

    function setRemoteFilter(name) {
      _remoteFilter = name || "all";
      applyStatus(_status);
      renderBranches();
    }

    function renderDiscoveredForks(data) {
      const box = document.getElementById("discovered-forks-list");
      if (!box) return;
      if (!data || !data.ok) {
        box.innerHTML = `<div class="branch-meta">${esc((data && data.error) || "Could not list GitHub forks (offline or private repo). Add manually below.")}</div>`;
        return;
      }
      _discoveredForks = data.forks || [];
      if (!_discoveredForks.length) {
        box.innerHTML = `<div class="branch-meta">No public forks found on GitHub for ${esc(data.origin_repo || "origin")} yet. Add one manually below.</div>`;
        return;
      }
      box.innerHTML = _discoveredForks.map(f => `
        <div class="remote-row">
          <div style="min-width:0;">
            <div><strong>${esc(f.full_name)}</strong> ${f.added ? '<span class="badge badge-ok">Added</span>' : ""}</div>
            <div class="remote-url">branch: ${esc(f.default_branch)}${f.pushed_at ? ` · pushed ${esc(f.pushed_at.slice(0, 10))}` : ""}</div>
          </div>
          <button type="button" class="${f.added ? "" : "primary"}" onclick="fetchDiscoveredFork('${esc(f.clone_url)}', '${esc(f.owner)}')">
            ${f.added ? "Refresh" : "Fetch Fork"}
          </button>
        </div>
      `).join("");
    }

    async function refreshForks() {
      try {
        const data = await apiGet("/api/forks");
        renderDiscoveredForks(data);
      } catch {
        renderDiscoveredForks({ ok: false, error: "Could not reach GitHub forks API." });
      }
    }

    async function fetchDiscoveredFork(url, owner) {
      setBusy(`Fetching ${owner}…`);
      try {
        const res = await apiPost("/api/remotes/add", { url, name: owner });
        if (!res.ok) {
          appendLog(`ERROR fetching fork ${owner}: ${res.error}`);
          return;
        }
        appendLog(`Fetched fork '${res.remote}' (${res.url}).`);
        _remoteFilter = res.remote;
        await refreshBranches(false);
        await refreshForks();
      } finally {
        setBusy(null);
      }
    }

    function renderBranches() {
      const q = (document.getElementById("branch-filter").value || "").trim().toLowerCase();
      const filtered = _branches.filter(b =>
        (_remoteFilter === "all" || b.remote === _remoteFilter) &&
        (!q ||
          b.ref.toLowerCase().includes(q) ||
          b.author.toLowerCase().includes(q) ||
          b.subject.toLowerCase().includes(q))
      );
      document.getElementById("branch-count").textContent = String(filtered.length);
      const wrap = document.getElementById("branch-list");
      if (!filtered.length) {
        wrap.innerHTML = '<div class="branch-meta">No matching remote branches found.</div>';
        return;
      }
      wrap.innerHTML = filtered.map(b => `
        <div class="branch-row ${b.is_current ? "current" : ""}">
          <div class="branch-main">
            <div class="branch-top">
              <span class="badge ${b.remote === "origin" ? "badge-neutral" : "badge-warn"}">${esc(b.remote)}</span>
              <span>${esc(b.branch)}</span>
              ${b.is_current ? '<span class="badge badge-ok">Active</span>' : ""}
            </div>
            <div class="branch-meta">${esc(b.commit)} · ${esc(b.author)} · ${esc(b.date_relative)}</div>
            <div style="font-size:0.8rem; color:var(--ink);">${esc(b.subject)}</div>
          </div>
          <div style="display:flex; gap:6px; align-items:center;">
            <button class="${b.is_current ? "primary" : ""}" onclick="pullBranch('${esc(b.remote)}', '${esc(b.branch)}', false)">
              ${b.is_current ? "Pull Latest" : "Pull / Switch"}
            </button>
          </div>
        </div>
      `).join("");
    }

    async function refreshBranches(doFetch = true) {
      setBusy(doFetch ? "Fetching…" : "Refreshing…");
      try {
        const data = await apiGet(`/api/branches?fetch=${doFetch ? 1 : 0}`);
        applyStatus(data.status);
        const warnBox = document.getElementById("fetch-warn");
        if (data.fetch_warning) {
          warnBox.style.display = "block";
          warnBox.textContent = `Fetch warning: ${data.fetch_warning}`;
        } else {
          warnBox.style.display = "none";
        }
        if (!data.ok) {
          appendLog(`ERROR: ${data.error}`);
          return;
        }
        _branches = data.branches || [];
        renderBranches();
        appendLog(`Loaded ${_branches.length} remote branch(es) across ${(_status.remotes || []).length} remote(s).`);
      } finally {
        setBusy(null);
      }
    }

    async function pullBranch(remote, branch, forceReset) {
      const syncDeps = document.getElementById("opt-deps").checked;
      const regReachy = document.getElementById("opt-reachy").checked;
      setBusy(`Updating ${remote}/${branch}…`);
      appendLog(`Starting ${forceReset ? "force sync" : "pull/switch"} -> ${remote}/${branch} …`);
      try {
        const res = await apiPost("/api/update", {
          remote,
          branch,
          sync_deps: syncDeps,
          register_reachy: regReachy,
          force_reset: !!forceReset,
        });
        if (res.stashed) {
          appendLog(`Stashed local tracked changes: ${res.stash_label} (restore via: git stash pop)`);
        }
        if (!res.ok) {
          appendLog(`ERROR: ${res.error}`);
          if (res.diverged) {
            const confirmForce = window.confirm(
              `Branch '${remote}/${branch}' has diverged or was force-pushed.\\n\\nReset local branch to match ${remote}/${branch} exactly? (Tracked local edits were safely stashed.)`
            );
            if (confirmForce) {
              await pullBranch(remote, branch, true);
              return;
            }
          }
          return;
        }
        if (res.updated) {
          appendLog(`Updated ${res.before_commit} -> ${res.after_commit} (local branch: ${res.local_branch})`);
          for (const c of res.commits || []) appendLog(`  * ${c}`);
        } else {
          appendLog(`Already up to date at ${res.after_commit} (${res.local_branch}).`);
        }
        appendLog(`.venv sync: ${res.deps_status}`);
        appendLog(`Reachy App: ${res.reachy_status}`);
        await refreshBranches(false);
      } finally {
        setBusy(null);
      }
    }

    async function addFork(ev) {
      ev.preventDefault();
      const url = document.getElementById("fork-url").value.trim();
      const name = document.getElementById("fork-name").value.trim();
      if (!url) return;
      const btn = document.getElementById("btn-add-fork");
      btn.disabled = true;
      setBusy("Fetching fork…");
      try {
        const res = await apiPost("/api/remotes/add", { url, name: name || null });
        if (!res.ok) {
          appendLog(`ERROR adding fork: ${res.error}`);
          return;
        }
        document.getElementById("fork-url").value = "";
        document.getElementById("fork-name").value = "";
        appendLog(`Added remote '${res.remote}' (${res.url}).`);
        _remoteFilter = res.remote;
        await refreshBranches(false);
        await refreshForks();
      } finally {
        btn.disabled = false;
        setBusy(null);
      }
    }

    async function removeFork(name) {
      setBusy(`Removing ${name}…`);
      try {
        const res = await apiPost("/api/remotes/remove", { name });
        if (!res.ok) {
          appendLog(`ERROR: ${res.error}`);
          return;
        }
        appendLog(`Removed remote '${name}'.`);
        await refreshBranches(false);
        await refreshForks();
      } finally {
        setBusy(null);
      }
    }

    async function closeUpdater() {
      appendLog("Closing updater server… You can close this browser tab.");
      await apiPost("/api/shutdown", {}).catch(() => {});
      window.close();
    }

    refreshBranches(true);
    refreshForks();
  </script>
</body>
</html>
"""


def pick_free_port(preferred_port: int = 8787, attempts: int = 15) -> int:
    """Return preferred_port if bindable, else next free localhost port (or 0 to auto-assign)."""
    if preferred_port == 0:
        return 0
    for offset in range(max(1, attempts)):
        cand = preferred_port + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    return 0


class UpdaterHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer bound to a specific Dona project root."""

    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], project_root: Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.shutdown_event = threading.Event()
        super().__init__(server_address, _UpdaterRequestHandler)


class _UpdaterRequestHandler(BaseHTTPRequestHandler):
    server: UpdaterHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # Keep terminal output tidy while UI runs

    def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        self._send_bytes(
            status,
            "application/json; charset=utf-8",
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        root = self.server.project_root

        if parsed.path == "/":
            self._send_bytes(HTTPStatus.OK, "text/html; charset=utf-8", _UPDATER_HTML.encode("utf-8"))
            return

        if parsed.path == "/icon.png":
            ico = root / "assets" / "icons" / "sunny_egg.png"
            if not ico.exists():
                ico = PROJECT_ROOT / "assets" / "icons" / "sunny_egg.png"
            if ico.exists():
                self._send_bytes(HTTPStatus.OK, "image/png", ico.read_bytes())
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
            return

        if parsed.path == "/api/branches":
            qs = parse_qs(parsed.query)
            do_fetch = qs.get("fetch", ["1"])[0] != "0"
            data = list_remote_branches(root, fetch=do_fetch)
            self._send_json(HTTPStatus.OK, data)
            return

        if parsed.path == "/api/forks":
            data = discover_github_forks(root)
            self._send_json(HTTPStatus.OK, data)
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        root = self.server.project_root
        body = self._read_json()

        if parsed.path == "/api/update":
            res = switch_and_update_branch(
                root,
                remote=str(body.get("remote") or "origin").strip(),
                branch=str(body.get("branch") or "main").strip(),
                sync_deps=bool(body.get("sync_deps", True)),
                register_reachy=bool(body.get("register_reachy", True)),
                force_reset=bool(body.get("force_reset", False)),
            )
            self._send_json(HTTPStatus.OK, res)
            return

        if parsed.path == "/api/remotes/add":
            res = add_remote_fork(
                root,
                url=str(body.get("url") or ""),
                name=str(body["name"]) if body.get("name") else None,
            )
            self._send_json(HTTPStatus.OK, res)
            return

        if parsed.path == "/api/remotes/remove":
            res = remove_remote_fork(root, name=str(body.get("name") or ""))
            self._send_json(HTTPStatus.OK, res)
            return

        if parsed.path == "/api/shutdown":
            self._send_json(HTTPStatus.OK, {"ok": True})
            threading.Timer(0.15, self._shutdown_server).start()
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def _shutdown_server(self) -> None:
        self.server.shutdown_event.set()
        self.server.shutdown()


def run_updater_ui(
    project_root: Path = PROJECT_ROOT,
    *,
    preferred_port: int = 8787,
    open_browser: bool = True,
) -> int:
    """Start the local updater web server and open it in the default browser."""
    port = pick_free_port(preferred_port)
    server = UpdaterHTTPServer(("127.0.0.1", port), project_root)
    actual_port = server.server_port
    url = f"http://127.0.0.1:{actual_port}"

    print("==============================================")
    print("  Update Dona - Branch & Fork UI")
    print(f"  Open in browser: {url}")
    print("  (Close from the web UI or press Ctrl+C here)")
    print("==============================================")

    if open_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        time.sleep(0.05)
    return 0
