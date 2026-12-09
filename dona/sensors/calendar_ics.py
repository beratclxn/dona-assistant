"""Zero-dependency RFC 5545 .ics calendar folder parser and sync manager."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import logging
from pathlib import Path
import re
import threading
from typing import TYPE_CHECKING, Any, Optional
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from dona.brain.state import DonaStateMachine

logger = logging.getLogger(__name__)

_BYDAY_MAP: dict[str, int] = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}


@dataclass(frozen=True)
class ICSEvent:
    """Normalized upcoming calendar event extracted from an .ics file."""

    uid: str
    title: str
    due_at: datetime
    source_file: str


def _unfold_ics(content: str) -> list[str]:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    unfolded = re.sub(r"\n[ \t]", "", normalized)
    return [line for line in unfolded.split("\n") if line.strip()]


def _unescape_ics_text(text: str) -> str:
    return (
        text.replace("\\n", " ")
        .replace("\\N", " ")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def _local_tzinfo():
    return datetime.now().astimezone().tzinfo or timezone.utc


def _parse_ics_datetime(raw_val: str, params: dict[str, str], local_tz) -> Optional[datetime]:
    val = raw_val.strip()
    if not val:
        return None
    if re.fullmatch(r"\d{8}", val) or params.get("VALUE", "").upper() == "DATE":
        try:
            d = datetime.strptime(val[:8], "%Y%m%d").date()
            return datetime(d.year, d.month, d.day, 9, 0, 0)
        except ValueError:
            return None

    if val.endswith("Z"):
        try:
            dt_utc = datetime.strptime(val, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return dt_utc.astimezone(local_tz).replace(tzinfo=None)
        except ValueError:
            return None

    m = re.fullmatch(r"(\d{8})T(\d{6})", val)
    if not m:
        return None
    try:
        naive = datetime.strptime(val, "%Y%m%dT%H%M%S")
    except ValueError:
        return None

    tzid = params.get("TZID")
    if tzid:
        try:
            src_tz = ZoneInfo(tzid)
            return naive.replace(tzinfo=src_tz).astimezone(local_tz).replace(tzinfo=None)
        except Exception:
            pass
    return naive


def _parse_prop_line(line: str) -> tuple[str, dict[str, str], str]:
    if ":" not in line:
        return line.upper(), {}, ""
    left, value = line.split(":", 1)
    parts = left.split(";")
    name = parts[0].strip().upper()
    params: dict[str, str] = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.strip().upper()] = v.strip()
    return name, params, value.strip()


def _parse_rrule(rule_str: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in rule_str.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().upper()] = v.strip().upper()
    return out


def _expand_rrule(
    dtstart: datetime,
    rule: dict[str, str],
    window_start: datetime,
    window_end: datetime,
    local_tz,
) -> list[datetime]:
    freq = rule.get("FREQ", "")
    if freq not in ("DAILY", "WEEKLY"):
        return [dtstart] if window_start <= dtstart <= window_end else []

    interval = max(1, int(rule.get("INTERVAL", "1")))
    count_limit = int(rule["COUNT"]) if "COUNT" in rule and rule["COUNT"].isdigit() else None
    until_dt = _parse_ics_datetime(rule["UNTIL"], {}, local_tz) if "UNTIL" in rule else None

    byday_raw = [tok.strip()[-2:] for tok in rule.get("BYDAY", "").split(",") if tok.strip()]
    byday_nums = sorted({_BYDAY_MAP[d] for d in byday_raw if d in _BYDAY_MAP})

    results: list[datetime] = []
    emitted_total = 0
    hard_end = min(window_end, until_dt) if until_dt is not None else window_end
    if hard_end < dtstart:
        return []

    if freq == "DAILY":
        cur = dtstart
        step = timedelta(days=interval)
        while cur <= hard_end and emitted_total < 2000:
            if not byday_nums or cur.weekday() in byday_nums:
                emitted_total += 1
                if count_limit is not None and emitted_total > count_limit:
                    break
                if window_start <= cur <= hard_end:
                    results.append(cur)
            cur += step
        return results

    # FREQ == WEEKLY
    target_days = byday_nums or [dtstart.weekday()]
    # Anchor at Monday of dtstart's week
    week_monday: date = dtstart.date() - timedelta(days=dtstart.weekday())
    while emitted_total < 2000:
        first_day_dt = datetime(
            week_monday.year,
            week_monday.month,
            week_monday.day,
            dtstart.hour,
            dtstart.minute,
            dtstart.second,
        )
        if first_day_dt > hard_end:
            break
        for wd in target_days:
            cand_date = week_monday + timedelta(days=wd)
            cand = datetime(
                cand_date.year,
                cand_date.month,
                cand_date.day,
                dtstart.hour,
                dtstart.minute,
                dtstart.second,
            )
            if cand < dtstart:
                continue
            if cand > hard_end:
                return results
            emitted_total += 1
            if count_limit is not None and emitted_total > count_limit:
                return results
            if window_start <= cand <= hard_end:
                results.append(cand)
        week_monday += timedelta(weeks=interval)
    return results


def parse_ics_text(
    content: str,
    source_file: str,
    window_start: datetime,
    window_end: datetime,
) -> list[ICSEvent]:
    """Parse VEVENT blocks from RFC 5545 text within [window_start, window_end]."""
    local_tz = _local_tzinfo()
    events: list[ICSEvent] = []
    in_event = False
    cur_props: list[tuple[str, dict[str, str], str]] = []

    def _finalize(props: list[tuple[str, dict[str, str], str]]) -> None:
        uid = ""
        title = "Calendar Event"
        dtstart: Optional[datetime] = None
        rrule: Optional[dict[str, str]] = None
        exdates: set[datetime] = set()

        for name, params, val in props:
            if name == "UID":
                uid = val
            elif name == "SUMMARY":
                cleaned = _unescape_ics_text(val)
                if cleaned:
                    title = cleaned
            elif name == "DTSTART":
                dtstart = _parse_ics_datetime(val, params, local_tz)
            elif name == "RRULE":
                rrule = _parse_rrule(val)
            elif name == "EXDATE":
                for piece in val.split(","):
                    ex = _parse_ics_datetime(piece, params, local_tz)
                    if ex is not None:
                        exdates.add(ex.replace(second=0, microsecond=0))

        if dtstart is None:
            return
        base_uid = uid or f"{source_file}:{title}:{dtstart.isoformat()}"

        if rrule is not None:
            occurrences = _expand_rrule(dtstart, rrule, window_start, window_end, local_tz)
        else:
            occurrences = [dtstart] if window_start <= dtstart <= window_end else []

        for occ in occurrences:
            if occ.replace(second=0, microsecond=0) in exdates:
                continue
            occ_uid = f"{base_uid}@{occ.strftime('%Y%m%dT%H%M%S')}"
            events.append(ICSEvent(uid=occ_uid, title=title, due_at=occ, source_file=source_file))

    for line in _unfold_ics(content):
        upper = line.strip().upper()
        if upper == "BEGIN:VEVENT":
            in_event = True
            cur_props = []
            continue
        if upper == "END:VEVENT":
            if in_event:
                _finalize(cur_props)
            in_event = False
            cur_props = []
            continue
        if in_event:
            cur_props.append(_parse_prop_line(line))

    return events


def parse_ics_file(
    path: Path,
    window_start: datetime,
    window_end: datetime,
) -> list[ICSEvent]:
    """Read and parse a single .ics file safely."""
    content = path.read_text(encoding="utf-8", errors="replace")
    return parse_ics_text(content, source_file=path.name, window_start=window_start, window_end=window_end)


class ICSCalendarManager:
    """Persists configured .ics folder and syncs upcoming events into DonaStateMachine."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        default_folder: str = "",
        managed_dir: Optional[Path] = None,
    ) -> None:
        self.config_path = config_path
        self.managed_dir = managed_dir
        self._lock = threading.Lock()
        self._folder: str = default_folder.strip()
        self._files: list[str] = []
        self._files_count: int = 0
        self._events_count: int = 0
        self._last_sync: Optional[str] = None
        self._last_error: Optional[str] = None
        self._load()

    def _load(self) -> None:
        if self.config_path is None or not self.config_path.exists():
            return
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("folder"), str):
                self._folder = data["folder"].strip()
        except Exception as exc:
            logger.warning("Failed reading calendar config %s: %s", self.config_path, exc)

    def _save_locked(self) -> None:
        if self.config_path is None:
            return
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(json.dumps({"folder": self._folder}, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed saving calendar config %s: %s", self.config_path, exc)

    def set_folder(self, folder_path: str, state: Optional["DonaStateMachine"] = None) -> dict[str, Any]:
        clean = folder_path.strip()
        if not clean:
            with self._lock:
                self._folder = ""
                self._files = []
                self._files_count = 0
                self._events_count = 0
                self._last_error = None
                self._save_locked()
            if state is not None:
                state.schedule = [item for item in state.schedule if item.source != "ics"]
            return {"ok": True, "calendar": self.status_dict()}

        resolved = Path(clean).expanduser()
        if not resolved.exists() or not resolved.is_dir():
            err = f"Folder not found: {resolved}"
            with self._lock:
                self._last_error = err
            return {"ok": False, "error": err, "calendar": self.status_dict()}

        with self._lock:
            self._folder = str(resolved)
            self._last_error = None
            self._save_locked()

        if state is not None:
            return self.sync(state)
        return {"ok": True, "calendar": self.status_dict()}

    def upload_ics(
        self,
        filename: str,
        content: str,
        state: Optional["DonaStateMachine"] = None,
    ) -> dict[str, Any]:
        """Save an uploaded .ics file into the managed/active folder and sync."""
        safe_name = Path(filename).name.strip()
        if not safe_name or safe_name in (".", ".."):
            return {"ok": False, "error": "Invalid filename"}
        if not safe_name.lower().endswith(".ics"):
            safe_name = f"{safe_name}.ics"

        upper = content.upper()
        if "BEGIN:VCALENDAR" not in upper and "BEGIN:VEVENT" not in upper:
            return {"ok": False, "error": "Invalid .ics file (missing VCALENDAR / VEVENT)"}

        with self._lock:
            base_dir = Path(self._folder).expanduser() if self._folder else self.managed_dir
            if base_dir is None:
                return {"ok": False, "error": "No calendar storage directory configured"}
            base_dir.mkdir(parents=True, exist_ok=True)
            self._folder = str(base_dir)
            self._last_error = None
            self._save_locked()

        (base_dir / safe_name).write_text(content, encoding="utf-8")
        if state is not None:
            res = self.sync(state)
            res["filename"] = safe_name
            return res

        with self._lock:
            self._files = [fp.name for fp in sorted(base_dir.glob("*.ics"))]
            self._files_count = len(self._files)
        return {"ok": True, "filename": safe_name, "calendar": self.status_dict()}

    def delete_ics(
        self,
        filename: str,
        state: Optional["DonaStateMachine"] = None,
    ) -> dict[str, Any]:
        """Remove a stored .ics file and resync Dona's schedule."""
        safe_name = Path(filename).name.strip()
        if not safe_name or safe_name in (".", ".."):
            return {"ok": False, "error": "Invalid filename"}

        with self._lock:
            base_dir = Path(self._folder).expanduser() if self._folder else self.managed_dir
        if base_dir is None:
            return {"ok": False, "error": "File not found"}
        target = base_dir / safe_name
        if not target.is_file():
            return {"ok": False, "error": f"File not found: {safe_name}"}

        target.unlink()
        if state is not None:
            return self.sync(state)
        with self._lock:
            self._files = [fp.name for fp in sorted(base_dir.glob("*.ics"))]
            self._files_count = len(self._files)
        return {"ok": True, "calendar": self.status_dict()}

    def sync(
        self,
        state: "DonaStateMachine",
        now: Optional[datetime] = None,
        horizon_hours: float = 48.0,
    ) -> dict[str, Any]:
        ref = now or datetime.now()
        with self._lock:
            folder_str = self._folder

        if not folder_str:
            return {"ok": True, "calendar": self.status_dict()}

        folder = Path(folder_str).expanduser()
        if not folder.exists() or not folder.is_dir():
            err = f"ICS folder not accessible: {folder}"
            with self._lock:
                self._last_error = err
            return {"ok": False, "error": err, "calendar": self.status_dict()}

        win_start = ref - timedelta(minutes=30)
        win_end = ref + timedelta(hours=horizon_hours)
        ics_files = sorted(folder.glob("*.ics"))
        parsed_by_uid: dict[str, ICSEvent] = {}

        for fp in ics_files:
            try:
                for ev in parse_ics_file(fp, win_start, win_end):
                    parsed_by_uid[ev.uid] = ev
            except Exception as exc:
                logger.warning("Failed parsing ICS file %s: %s", fp, exc)

        acked_uids = {
            item.uid
            for item in state.schedule
            if item.source == "ics" and item.acknowledged and item.uid
        }
        non_ics = [item for item in state.schedule if item.source != "ics"]

        from dona.brain.state import ScheduleItem

        imported = [
            ScheduleItem(
                title=ev.title,
                due_at=ev.due_at,
                acknowledged=(ev.uid in acked_uids),
                source="ics",
                uid=ev.uid,
            )
            for ev in parsed_by_uid.values()
        ]
        state.schedule = sorted([*non_ics, *imported], key=lambda item: item.due_at)

        with self._lock:
            self._files = [fp.name for fp in ics_files]
            self._files_count = len(ics_files)
            self._events_count = len(imported)
            self._last_sync = ref.strftime("%H:%M:%S")
            self._last_error = None
            status = self.status_dict_locked()
        return {"ok": True, "calendar": status}

    def status_dict_locked(self) -> dict[str, Any]:
        return {
            "folder": self._folder,
            "enabled": bool(self._folder),
            "files": list(self._files),
            "files_count": self._files_count,
            "events_count": self._events_count,
            "last_sync": self._last_sync,
            "last_error": self._last_error,
        }

    def status_dict(self) -> dict[str, Any]:
        with self._lock:
            return self.status_dict_locked()
