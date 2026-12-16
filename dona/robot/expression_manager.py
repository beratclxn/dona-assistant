"""Config-driven Reachy Mini expression manager using Hugging Face RecordedMoves."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import math
from pathlib import Path
import random
import threading
import time
from typing import Any, Callable, Optional

import numpy as np
import yaml

from dona.robot.controller import RobotInterface

logger = logging.getLogger(__name__)

DEFAULT_EXPRESSIONS_YAML = Path(__file__).resolve().parent / "expressions.yaml"

try:
    from reachy_mini.motion.move import Move as _SDKMove
except Exception:  # pragma: no cover - fallback when reachy_mini SDK is absent
    class _SDKMove:  # type: ignore[no-redef]
        @property
        def sound_path(self) -> Optional[Path]:
            return None

        @property
        def duration(self) -> float:
            raise NotImplementedError

        def evaluate(self, t: float):
            raise NotImplementedError


def _default_move_loader(dataset_id: str) -> Any:
    """Load RecordedMoves from Hugging Face Hub/cache for a given dataset ID."""
    from reachy_mini.motion.recorded_move import RecordedMoves

    return RecordedMoves(dataset_id)


class TimeScaledMove(_SDKMove):
    """Wraps a Move/RecordedMove with playback speed scaling and an optional end-pose hold."""

    def __init__(self, base_move: Any, speed: float = 1.0, hold_sec: float = 0.0) -> None:
        if speed <= 0.0:
            raise ValueError(f"speed must be positive, got {speed}")
        if hold_sec < 0.0:
            raise ValueError(f"hold_sec must be non-negative, got {hold_sec}")

        self._base_move = base_move
        self.speed = float(speed)
        self.hold_sec = float(hold_sec)
        self._base_duration = max(0.0, float(getattr(base_move, "duration", 0.0)))

        # RecordedMove.evaluate(t) raises when t >= timestamps[-1], so clamp strictly below it.
        timestamps = getattr(base_move, "timestamps", None)
        if timestamps and len(timestamps) > 0:
            self._safe_max_t = max(0.0, float(timestamps[-1]) - 1e-4)
        else:
            self._safe_max_t = max(0.0, self._base_duration - 1e-3)

        base_desc = getattr(base_move, "description", type(base_move).__name__)
        self.description = f"{base_desc} (speed={self.speed:.2f}x, hold={self.hold_sec:.2f}s)"

    @property
    def sound_path(self) -> Optional[Path]:
        return getattr(self._base_move, "sound_path", None)

    @property
    def duration(self) -> float:
        return (self._base_duration / self.speed) + self.hold_sec

    def evaluate(self, t: float):
        src_t = min(max(0.0, float(t) * self.speed), self._safe_max_t)
        return self._base_move.evaluate(src_t)


def _build_head_pose_4x4(
    *,
    z_mm: float = 0.0,
    roll_deg: float = 0.0,
    pitch_deg: float = 0.0,
    yaw_deg: float = 0.0,
) -> np.ndarray:
    """Create a 4x4 homogeneous head pose matrix using Reachy SDK or scipy fallback."""
    try:
        from reachy_mini.utils import create_head_pose

        return np.asarray(
            create_head_pose(
                z=float(z_mm),
                roll=float(roll_deg),
                pitch=float(pitch_deg),
                yaw=float(yaw_deg),
                mm=True,
                degrees=True,
            ),
            dtype=np.float64,
        )
    except Exception:
        from scipy.spatial.transform import Rotation

        pose = np.eye(4, dtype=np.float64)
        pose[:3, :3] = Rotation.from_euler(
            "xyz",
            [float(roll_deg), float(pitch_deg), float(yaw_deg)],
            degrees=True,
        ).as_matrix()
        pose[2, 3] = float(z_mm) / 1000.0
        return pose


class IdleBreathingMove(_SDKMove):
    """Subtle organic breathing, micro-glance, and antenna sway move for idle state."""

    def __init__(
        self,
        *,
        duration_sec: float = 12.0,
        breathing_period_sec: float = 4.5,
        pitch_amp_deg: float = 2.2,
        z_amp_mm: float = 2.0,
        yaw_amp_deg: float = 7.5,
        roll_amp_deg: float = 2.8,
        antenna_base_deg: float = 8.0,
        antenna_amp_deg: float = 6.5,
        phase_offset_sec: float = 0.0,
        gaze_provider: Optional[Callable[[], tuple[float, float, float]]] = None,
        max_yaw_rate_deg_s: float = 25.0,
        max_pitch_rate_deg_s: float = 18.0,
        weight_slew_rate: float = 1.5,
    ) -> None:
        self._duration = max(0.5, float(duration_sec))
        self.breathing_period_sec = max(0.5, float(breathing_period_sec))
        self.pitch_amp_deg = float(pitch_amp_deg)
        self.z_amp_mm = float(z_amp_mm)
        self.yaw_amp_deg = float(yaw_amp_deg)
        self.roll_amp_deg = float(roll_amp_deg)
        self.antenna_base_deg = float(antenna_base_deg)
        self.antenna_amp_deg = float(antenna_amp_deg)
        self.phase_offset_sec = float(phase_offset_sec)
        self._gaze_provider = gaze_provider
        self.max_yaw_rate_deg_s = max(1.0, float(max_yaw_rate_deg_s))
        self.max_pitch_rate_deg_s = max(1.0, float(max_pitch_rate_deg_s))
        self.weight_slew_rate = max(0.1, float(weight_slew_rate))
        self._prev_t: Optional[float] = None
        self._smooth_yaw_deg: float = 0.0
        self._smooth_pitch_deg: float = 0.0
        self._smooth_weight: float = 0.0
        self.description = "idle_breathing"

    @property
    def sound_path(self) -> Optional[Path]:
        return None

    @property
    def duration(self) -> float:
        return self._duration

    def evaluate(self, t: float):
        u = max(0.0, float(t)) + self.phase_offset_sec
        breath = math.sin(2.0 * math.pi * u / self.breathing_period_sec)
        breathing_pitch_deg = self.pitch_amp_deg * breath
        z_mm = self.z_amp_mm * breath

        # Incommensurate slow waves produce natural, non-repetitive micro-glances.
        wander_yaw_deg = self.yaw_amp_deg * (
            0.65 * math.sin(2.0 * math.pi * u / 13.0)
            + 0.35 * math.sin(2.0 * math.pi * u / 21.3 + 0.8)
        )
        wander_roll_deg = self.roll_amp_deg * math.sin(2.0 * math.pi * u / 9.7 + 0.4)

        gaze_yaw = 0.0
        gaze_pitch = 0.0
        weight = 0.0
        if self._gaze_provider is not None:
            try:
                gaze_yaw, gaze_pitch, raw_w = self._gaze_provider()
                weight = max(0.0, min(1.0, float(raw_w)))
            except Exception:
                weight = 0.0

        t_val = max(0.0, float(t))
        if self._prev_t is None or t_val < self._prev_t:
            self._smooth_yaw_deg = float(gaze_yaw)
            self._smooth_pitch_deg = float(gaze_pitch)
            self._smooth_weight = float(weight)
        else:
            dt = min(0.25, t_val - self._prev_t)
            if dt > 0.0:
                dy = max(-self.max_yaw_rate_deg_s * dt, min(self.max_yaw_rate_deg_s * dt, float(gaze_yaw) - self._smooth_yaw_deg))
                dp = max(-self.max_pitch_rate_deg_s * dt, min(self.max_pitch_rate_deg_s * dt, float(gaze_pitch) - self._smooth_pitch_deg))
                dw = max(-self.weight_slew_rate * dt, min(self.weight_slew_rate * dt, float(weight) - self._smooth_weight))
                self._smooth_yaw_deg += dy
                self._smooth_pitch_deg += dp
                self._smooth_weight += dw
        self._prev_t = t_val

        sw = max(0.0, min(1.0, self._smooth_weight))
        yaw_deg = sw * self._smooth_yaw_deg + (1.0 - sw) * wander_yaw_deg
        pitch_deg = sw * self._smooth_pitch_deg + breathing_pitch_deg
        roll_deg = (1.0 - 0.5 * sw) * wander_roll_deg

        ant_common = self.antenna_amp_deg * math.sin(2.0 * math.pi * u / 5.8 + 0.3)
        ant_asym = (0.35 * self.antenna_amp_deg) * math.sin(2.0 * math.pi * u / 8.3 + 1.1)
        antennas = np.deg2rad(
            [
                self.antenna_base_deg + ant_common + ant_asym,
                self.antenna_base_deg + ant_common - ant_asym,
            ]
        ).astype(np.float64)

        head_pose = _build_head_pose_4x4(
            z_mm=z_mm,
            roll_deg=roll_deg,
            pitch_deg=pitch_deg,
            yaw_deg=yaw_deg,
        )
        return head_pose, antennas, 0.0


@dataclass(frozen=True)
class MoveStep:
    """Single resolved expression move in a sequence."""

    name: str
    dataset: str = "primary"
    speed: float = 1.0
    hold_sec: float = 0.0
    optional: bool = False


@dataclass
class PlaybackResult:
    """Structured result returned by ExpressionManager.play()."""

    accepted: bool
    category: str
    moves: list[str]
    priority: int
    preempted: bool = False
    reason: str = ""
    steps: list[MoveStep] = field(default_factory=list)
    step_index: Optional[int] = None


@dataclass
class _PlaybackJob:
    generation: int
    category: str
    steps: list[MoveStep]
    priority: int
    fallback_gesture: str
    cancel_event: threading.Event
    done_event: threading.Event
    patience: Optional[int] = None
    is_idle: bool = False


class ExpressionManager:
    """Coordinates Reachy Mini recorded emotion playback with priority and escalation state."""

    def __init__(
        self,
        robot: Optional[RobotInterface] = None,
        config_path: Path | str | None = None,
        *,
        primary_dataset: Optional[str] = None,
        side_eye_dataset: Optional[str] = None,
        move_loader: Optional[Callable[[str], Any]] = None,
        dry_run: bool = False,
        rng: Optional[random.Random] = None,
        auto_idle: bool = False,
        gaze_provider: Optional[Callable[[], tuple[float, float, float]]] = None,
    ) -> None:
        self.robot = robot
        self.config_path = Path(config_path) if config_path else DEFAULT_EXPRESSIONS_YAML
        self._config = self._load_yaml(self.config_path)

        datasets_cfg = dict(self._config.get("datasets") or {})
        if primary_dataset:
            datasets_cfg["primary"] = primary_dataset
        if side_eye_dataset is not None and side_eye_dataset != "":
            datasets_cfg["community_side_eye"] = side_eye_dataset
        self.datasets: dict[str, str] = {str(k): str(v or "").strip() for k, v in datasets_cfg.items()}

        playback_cfg = dict(self._config.get("playback") or {})
        self.initial_goto_duration = float(playback_cfg.get("initial_goto_duration", 1.0))
        self.play_frequency = float(playback_cfg.get("play_frequency", 100.0))
        self.play_sound = bool(playback_cfg.get("play_sound", False))

        self.priorities: dict[str, int] = {
            str(k): int(v) for k, v in (self._config.get("priorities") or {}).items()
        }
        self.categories: dict[str, dict[str, Any]] = dict(self._config.get("categories") or {})
        self.idle_config: dict[str, Any] = dict(self._config.get("idle") or {})
        self._idle_priority = self._resolve_priority(self.idle_config.get("priority", "idle"), default=0)

        self._move_loader = move_loader or _default_move_loader
        self.dry_run = bool(dry_run)
        self._rng = rng or random.Random()

        self._library_cache: dict[str, Optional[Any]] = {}
        self._warned_missing_datasets: set[str] = set()
        self._last_move_by_key: dict[str, str] = {}
        self._escalation_state: dict[str, int] = {}

        self._cv = threading.Condition()
        self._closed = False
        self._generation = 0
        self._is_playing = False
        self._active_priority = -1
        self._active_category: Optional[str] = None
        self._active_moves: list[str] = []
        self._last_played: Optional[dict[str, Any]] = None
        self._active_job: Optional[_PlaybackJob] = None
        self._pending_job: Optional[_PlaybackJob] = None
        self._idle_enabled: bool = bool(auto_idle and self.idle_config.get("enabled", True))
        self._idle_phase_sec: float = 0.0
        self._last_was_idle: bool = False
        self._gaze_provider = gaze_provider

        self._worker = threading.Thread(
            target=self._worker_loop,
            name="ExpressionPlayer",
            daemon=True,
        )
        self._worker.start()

    @staticmethod
    def _load_yaml(path: Path) -> dict[str, Any]:
        if not path.exists():
            raise FileNotFoundError(f"Expression configuration not found: {path}")
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"Invalid expression YAML structure in {path}")
        return loaded

    def list_categories(self) -> list[str]:
        """Return all configured expression category names."""
        return list(self.categories.keys())

    def get_escalation_step(self, category: str) -> int:
        """Return the current escalation step index for a stateful category."""
        with self._cv:
            return int(self._escalation_state.get(category, 0))

    def advance_escalation(self, category: str) -> int:
        """Advance and return the escalation step clamped to the category's max index."""
        cat_cfg = self.categories.get(category, {})
        steps = cat_cfg.get("escalation_steps") or []
        max_idx = max(0, len(steps) - 1)
        with self._cv:
            cur = int(self._escalation_state.get(category, 0))
            nxt = min(max_idx, cur + 1)
            self._escalation_state[category] = nxt
            return nxt

    def reset_escalation(self, category: str) -> None:
        """Reset escalation state and variant memory when a situation ends."""
        with self._cv:
            self._escalation_state[category] = 0
            self._last_move_by_key.pop(category, None)
            prefix = f"{category}:"
            for key in [k for k in self._last_move_by_key if k.startswith(prefix)]:
                self._last_move_by_key.pop(key, None)

    @staticmethod
    def being_late_step_for_minutes(minutes_left: float) -> int:
        """Map minutes remaining before departure to the 4 being_late escalation stages."""
        if minutes_left > 10.0:
            return 0  # ~15m left -> inquiring2
        if minutes_left > 2.0:
            return 1  # ~5m left -> come1
        if minutes_left > -2.0:
            return 2  # at departure time -> uncertain1
        return 3  # overdue -> frustrated1

    def _resolve_priority(self, spec: Any, default: int = 50) -> int:
        if isinstance(spec, int):
            return spec
        if isinstance(spec, str):
            return int(self.priorities.get(spec, default))
        return default

    def _get_library(self, dataset_key_or_id: str) -> Optional[Any]:
        """Lazy-load and cache a RecordedMoves library; degrade cleanly if offline/unconfigured."""
        dataset_id = self.datasets.get(dataset_key_or_id, dataset_key_or_id).strip()
        if not dataset_id:
            if dataset_key_or_id not in self._warned_missing_datasets:
                self._warned_missing_datasets.add(dataset_key_or_id)
                logger.info("Optional expression dataset '%s' is not configured; skipping.", dataset_key_or_id)
            return None

        if dataset_id in self._library_cache:
            return self._library_cache[dataset_id]

        try:
            lib = self._move_loader(dataset_id)
            self._library_cache[dataset_id] = lib
            return lib
        except Exception as exc:
            self._library_cache[dataset_id] = None
            if dataset_id not in self._warned_missing_datasets:
                self._warned_missing_datasets.add(dataset_id)
                logger.warning("Could not load expression dataset '%s': %s", dataset_id, exc)
            return None

    def _available_move_names(self, dataset_key: str) -> Optional[set[str]]:
        if self.dry_run:
            return None
        lib = self._get_library(dataset_key)
        if lib is None:
            return set()
        if hasattr(lib, "list_moves"):
            try:
                return set(lib.list_moves())
            except Exception:
                return None
        moves_dict = getattr(lib, "moves", None)
        if isinstance(moves_dict, dict):
            return set(moves_dict.keys())
        return None

    def _pick_without_repeat(
        self,
        key: str,
        candidates: list[str],
        available: Optional[set[str]],
        patience: Optional[int],
    ) -> Optional[str]:
        if not candidates:
            return None

        filtered = [m for m in candidates if available is None or m in available]
        if not filtered:
            # Retain the first candidate so downstream playback can attempt or fall back cleanly.
            return candidates[0] if available is None else None

        if len(filtered) == 1:
            self._last_move_by_key[key] = filtered[0]
            return filtered[0]

        last_move = self._last_move_by_key.get(key)
        pool = [m for m in filtered if m != last_move] or list(filtered)

        # When Dona's patience is very low, favor later/more intense variants without repeating.
        if patience is not None and patience <= 30 and len(pool) > 1:
            weights = [idx + 1 for idx in range(len(pool))]
            chosen = self._rng.choices(pool, weights=weights, k=1)[0]
        else:
            chosen = self._rng.choice(pool)

        self._last_move_by_key[key] = chosen
        return chosen

    def _resolve_category(
        self,
        category: str,
        *,
        patience: Optional[int],
        event_type: Optional[str],
        step: Optional[int],
        advance: bool,
        priority_override: Optional[int | str],
    ) -> tuple[list[MoveStep], int, str, Optional[int]]:
        if category == "idle":
            prio = (
                self._resolve_priority(priority_override, default=self._idle_priority)
                if priority_override is not None
                else self._idle_priority
            )
            return [MoveStep(name="idle_breathing", dataset="__idle__")], prio, "calm_idle", None

        cat_cfg = self.categories.get(category)
        if cat_cfg is None:
            raise KeyError(f"Unknown expression category: {category}")

        default_prio = self._resolve_priority(cat_cfg.get("priority", "normal"))
        fallback_gesture = str(cat_cfg.get("fallback_gesture", "calm_idle"))
        resolved_step_idx: Optional[int] = None

        # 1. Event-typed dispatch (e.g., sudden_change -> surprised / fear / furious / oops)
        if "event_types" in cat_cfg:
            ev_map: dict[str, dict[str, Any]] = cat_cfg["event_types"] or {}
            ev_key = (event_type or cat_cfg.get("default_event_type") or next(iter(ev_map), "")).strip()
            if ev_key not in ev_map:
                raise KeyError(f"Unknown event_type '{ev_key}' for category '{category}'")
            sub = ev_map[ev_key]
            prio = self._resolve_priority(sub.get("priority", default_prio), default=default_prio)
            if priority_override is not None:
                prio = self._resolve_priority(priority_override, default=prio)
            sub_fallback = str(sub.get("fallback_gesture", fallback_gesture))
            avail = self._available_move_names("primary")
            picked = self._pick_without_repeat(
                f"{category}:{ev_key}",
                list(sub.get("moves") or []),
                avail,
                patience,
            )
            steps = [MoveStep(name=picked)] if picked else []
            return steps, prio, sub_fallback, None

        # 2. Explicit multi-move sequence (e.g., suspicious -> slow curious1 + optional side-eye)
        if "sequence" in cat_cfg:
            prio = (
                self._resolve_priority(priority_override, default=default_prio)
                if priority_override is not None
                else default_prio
            )
            steps = []
            for item in cat_cfg.get("sequence") or []:
                steps.append(
                    MoveStep(
                        name=str(item["move"]),
                        dataset=str(item.get("dataset", "primary")),
                        speed=float(item.get("speed", 1.0)),
                        hold_sec=float(item.get("hold_sec", 0.0)),
                        optional=bool(item.get("optional", False)),
                    )
                )
            return steps, prio, fallback_gesture, None

        # 3. Escalation sequences (morning_alarm, being_late)
        if "escalation_steps" in cat_cfg:
            esc_steps: list[list[str]] = list(cat_cfg.get("escalation_steps") or [])
            max_idx = max(0, len(esc_steps) - 1)
            with self._cv:
                if step is not None:
                    resolved_step_idx = max(0, min(max_idx, int(step)))
                    self._escalation_state[category] = resolved_step_idx
                else:
                    resolved_step_idx = max(0, min(max_idx, int(self._escalation_state.get(category, 0))))
                    if advance:
                        self._escalation_state[category] = min(max_idx, resolved_step_idx + 1)

            candidates = list(esc_steps[resolved_step_idx]) if esc_steps else []
            avail = self._available_move_names("primary")
            picked = self._pick_without_repeat(
                f"{category}:step:{resolved_step_idx}",
                candidates,
                avail,
                patience,
            )
            prio = (
                self._resolve_priority(priority_override, default=default_prio)
                if priority_override is not None
                else default_prio
            )
            steps = [MoveStep(name=picked)] if picked else []
            return steps, prio, fallback_gesture, resolved_step_idx

        # 4. Standard randomized move pool (with no consecutive repeats)
        avail = self._available_move_names("primary")
        picked = self._pick_without_repeat(
            category,
            list(cat_cfg.get("moves") or []),
            avail,
            patience,
        )
        prio = (
            self._resolve_priority(priority_override, default=default_prio)
            if priority_override is not None
            else default_prio
        )
        steps = [MoveStep(name=picked)] if picked else []
        return steps, prio, fallback_gesture, None

    def play(
        self,
        category: str,
        patience: Optional[int] = None,
        *,
        event_type: Optional[str] = None,
        step: Optional[int] = None,
        advance: bool = False,
        priority: Optional[int | str] = None,
        blocking: bool = False,
        extra_categories: Optional[list[str]] = None,
        force: bool = False,
    ) -> PlaybackResult:
        """Select and play an expression for the given category respecting priority rules."""
        with self._cv:
            if self._closed:
                return PlaybackResult(
                    accepted=False,
                    category=category,
                    moves=[],
                    priority=0,
                    reason="manager_closed",
                )

        steps, effective_priority, fallback_gesture, step_idx = self._resolve_category(
            category,
            patience=patience,
            event_type=event_type,
            step=step,
            advance=advance,
            priority_override=priority,
        )

        if extra_categories:
            for extra_cat in extra_categories:
                extra_steps, extra_prio, _, _ = self._resolve_category(
                    extra_cat,
                    patience=patience,
                    event_type=None,
                    step=None,
                    advance=False,
                    priority_override=None,
                )
                steps.extend(extra_steps)
                effective_priority = max(effective_priority, extra_prio)

        move_names = [s.name for s in steps]
        need_hw_cancel = False

        with self._cv:
            if self._is_playing:
                if effective_priority <= self._active_priority and not force:
                    logger.debug(
                        "Ignoring expression '%s' (priority %d <= active '%s' priority %d).",
                        category,
                        effective_priority,
                        self._active_category,
                        self._active_priority,
                    )
                    return PlaybackResult(
                        accepted=False,
                        category=category,
                        moves=move_names,
                        priority=effective_priority,
                        preempted=False,
                        reason="lower_or_equal_priority_busy",
                        steps=list(steps),
                        step_index=step_idx,
                    )

                # Higher priority: cancel currently active expression and preempt cleanly.
                need_hw_cancel = True
                if self._active_job is not None:
                    self._active_job.cancel_event.set()
                if self._pending_job is not None:
                    self._pending_job.cancel_event.set()
                    self._pending_job.done_event.set()
                    self._pending_job = None

            self._generation += 1
            job = _PlaybackJob(
                generation=self._generation,
                category=category,
                steps=steps,
                priority=effective_priority,
                fallback_gesture=fallback_gesture,
                cancel_event=threading.Event(),
                done_event=threading.Event(),
                patience=patience,
                is_idle=(category == "idle"),
            )
            self._is_playing = True
            self._active_priority = effective_priority
            self._active_category = category
            self._active_moves = move_names
            self._pending_job = job
            self._cv.notify_all()

        if need_hw_cancel and self.robot is not None and not self.dry_run:
            self.robot.cancel_move(stop_audio=False)

        if blocking:
            job.done_event.wait()

        return PlaybackResult(
            accepted=True,
            category=category,
            moves=move_names,
            priority=effective_priority,
            preempted=need_hw_cancel,
            reason="ok",
            steps=steps,
            step_index=step_idx,
        )

    def start_idle(self) -> None:
        """Enable automatic subtle breathing idle motion when no expression is active."""
        with self._cv:
            if not self.idle_config.get("enabled", True):
                return
            self._idle_enabled = True
            self._cv.notify_all()

    def stop_idle(self) -> None:
        """Disable automatic idle motion and cancel an ongoing idle cycle cleanly."""
        cancel_hw = False
        with self._cv:
            self._idle_enabled = False
            self._last_was_idle = False
            if self._active_job is not None and self._active_job.is_idle:
                self._active_job.cancel_event.set()
                cancel_hw = True
            if self._pending_job is not None and self._pending_job.is_idle:
                self._pending_job.cancel_event.set()
                self._pending_job.done_event.set()
                self._pending_job = None
            self._cv.notify_all()
        if cancel_hw and self.robot is not None and not self.dry_run:
            self.robot.cancel_move(stop_audio=False)

    def stop(self) -> None:
        """Cancel any active or queued expression without shutting down the worker thread."""
        with self._cv:
            if self._active_job is not None:
                self._active_job.cancel_event.set()
            if self._pending_job is not None:
                self._pending_job.cancel_event.set()
                self._pending_job.done_event.set()
                self._pending_job = None
            self._cv.notify_all()
        if self.robot is not None and not self.dry_run:
            self.robot.cancel_move(stop_audio=False)

    def wait_idle(self, timeout: Optional[float] = None) -> bool:
        """Block until any non-idle expression finishes or timeout expires."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cv:
            while self._pending_job is not None or (
                self._is_playing and self._active_category != "idle"
            ):
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._cv.wait(timeout=remaining)
                else:
                    self._cv.wait(timeout=0.1)
            return True

    def close(self) -> None:
        """Stop playback and terminate the background worker thread."""
        with self._cv:
            self._closed = True
            self._idle_enabled = False
            if self._active_job is not None:
                self._active_job.cancel_event.set()
            if self._pending_job is not None:
                self._pending_job.cancel_event.set()
                self._pending_job.done_event.set()
                self._pending_job = None
            self._cv.notify_all()
        if self.robot is not None and not self.dry_run:
            self.robot.cancel_move(stop_audio=False)
        if self._worker.is_alive():
            self._worker.join(timeout=2.0)

    def get_status(self) -> dict[str, Any]:
        """Expose current expression playback and escalation state for telemetry/Admin UI."""
        with self._cv:
            return {
                "is_playing": self._is_playing,
                "active_category": self._active_category,
                "active_priority": self._active_priority if self._is_playing else 0,
                "active_moves": list(self._active_moves) if self._is_playing else [],
                "idle_enabled": self._idle_enabled,
                "is_idle_moving": bool(self._is_playing and self._active_category == "idle"),
                "escalation": dict(self._escalation_state),
                "last_played": dict(self._last_played) if self._last_played else None,
            }

    def set_gaze_provider(
        self,
        provider: Optional[Callable[[], tuple[float, float, float]]],
    ) -> None:
        """Attach or clear a dynamic (yaw_deg, pitch_deg, weight) gaze provider for idle."""
        with self._cv:
            self._gaze_provider = provider

    def _build_idle_move(self) -> IdleBreathingMove:
        cfg = self.idle_config
        return IdleBreathingMove(
            duration_sec=float(cfg.get("cycle_duration_sec", 12.0)),
            breathing_period_sec=float(cfg.get("breathing_period_sec", 4.5)),
            pitch_amp_deg=float(cfg.get("pitch_amp_deg", 2.2)),
            z_amp_mm=float(cfg.get("z_amp_mm", 2.0)),
            yaw_amp_deg=float(cfg.get("yaw_amp_deg", 7.5)),
            roll_amp_deg=float(cfg.get("roll_amp_deg", 2.8)),
            antenna_base_deg=float(cfg.get("antenna_base_deg", 8.0)),
            antenna_amp_deg=float(cfg.get("antenna_amp_deg", 6.5)),
            phase_offset_sec=self._idle_phase_sec,
            gaze_provider=self._gaze_provider,
        )

    def _worker_loop(self) -> None:
        while True:
            job: Optional[_PlaybackJob] = None
            with self._cv:
                while self._pending_job is None and not self._closed:
                    if not self._idle_enabled:
                        self._cv.wait()
                        continue

                    if not self._last_was_idle:
                        resume_delay = max(0.0, float(self.idle_config.get("resume_delay_sec", 1.5)))
                        if resume_delay > 0.0:
                            deadline = time.monotonic() + resume_delay
                            while (
                                not self._closed
                                and self._pending_job is None
                                and self._idle_enabled
                            ):
                                remaining = deadline - time.monotonic()
                                if remaining <= 0.0:
                                    break
                                self._cv.wait(timeout=remaining)
                        if self._closed or not self._idle_enabled or self._pending_job is not None:
                            continue

                    self._generation += 1
                    job = _PlaybackJob(
                        generation=self._generation,
                        category="idle",
                        steps=[MoveStep(name="idle_breathing", dataset="__idle__")],
                        priority=self._idle_priority,
                        fallback_gesture="calm_idle",
                        cancel_event=threading.Event(),
                        done_event=threading.Event(),
                        is_idle=True,
                    )
                    break

                if self._closed and self._pending_job is None and job is None:
                    return

                if self._pending_job is not None:
                    job = self._pending_job
                    self._pending_job = None

                assert job is not None
                self._active_job = job
                self._is_playing = True
                self._active_priority = job.priority
                self._active_category = job.category
                self._active_moves = [s.name for s in job.steps]

            try:
                self._execute_job(job)
            except Exception as exc:
                logger.warning("Expression playback error (%s): %s", job.category, exc)
            finally:
                with self._cv:
                    self._last_was_idle = bool(job.is_idle and not job.cancel_event.is_set())
                    self._last_played = {
                        "category": job.category,
                        "moves": [s.name for s in job.steps],
                        "priority": job.priority,
                        "cancelled": job.cancel_event.is_set(),
                        "ts": time.time(),
                    }
                    self._active_job = None
                    if self._pending_job is None:
                        self._is_playing = False
                        self._active_priority = -1
                        self._active_category = None
                        self._active_moves = []
                    job.done_event.set()
                    self._cv.notify_all()

    def _execute_job(self, job: _PlaybackJob) -> None:
        if not job.steps:
            return

        if job.is_idle or any(s.dataset == "__idle__" for s in job.steps):
            idle_move = self._build_idle_move()
            goto_dur = (
                0.0
                if (job.is_idle and self._last_was_idle)
                else float(self.idle_config.get("initial_goto_duration", 0.8))
            )
            idle_freq = float(self.idle_config.get("play_frequency", 50.0))
            if self.dry_run:
                logger.info(
                    "[Dry-Run Expression] category=idle move=idle_breathing duration=%.2fs phase=%.2fs prio=%d",
                    idle_move.duration,
                    self._idle_phase_sec,
                    job.priority,
                )
                self._idle_phase_sec += idle_move.duration
                return
            if self.robot is not None:
                t0 = time.monotonic()
                self.robot.play_move(
                    idle_move,
                    initial_goto_duration=goto_dur,
                    play_frequency=idle_freq,
                    sound=False,
                )
                self._idle_phase_sec += max(0.0, time.monotonic() - t0)
            return

        if self.dry_run:
            for step in job.steps:
                if job.cancel_event.is_set():
                    return
                logger.info(
                    "[Dry-Run Expression] category=%s move=%s speed=%.2fx hold=%.2fs prio=%d",
                    job.category,
                    step.name,
                    step.speed,
                    step.hold_sec,
                    job.priority,
                )
            return

        played_any = False
        for step in job.steps:
            if job.cancel_event.is_set():
                return

            lib = self._get_library(step.dataset)
            if lib is None:
                if step.optional:
                    continue
                break

            try:
                move = lib.get(step.name)
            except Exception as exc:
                if step.optional:
                    logger.info("Optional move '%s' not found in '%s': %s", step.name, step.dataset, exc)
                    continue
                logger.warning("Move '%s' unavailable in '%s': %s", step.name, step.dataset, exc)
                continue

            if step.speed != 1.0 or step.hold_sec > 0.0:
                move = TimeScaledMove(move, speed=step.speed, hold_sec=step.hold_sec)

            if self.robot is None:
                played_any = True
                continue

            ok = self.robot.play_move(
                move,
                initial_goto_duration=self.initial_goto_duration,
                play_frequency=self.play_frequency,
                sound=self.play_sound,
            )
            if ok:
                played_any = True
            else:
                logger.debug("robot.play_move returned False for %s (%s)", step.name, job.category)

        # Fallback to procedural gesture if dataset moves couldn't be loaded or played.
        if not played_any and not job.cancel_event.is_set() and self.robot is not None:
            self.robot.gesture(job.fallback_gesture)
