"""Premade live demo scenarios that temporarily override sensors with clear simulation state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import threading
import time
from typing import TYPE_CHECKING, Any, Optional

from dona.sensors.iaq import BME680IAQProcessor, IAQAssessment, SensorReading, make_reading

if TYPE_CHECKING:
    from dona.brain.state import DonaStateMachine


@dataclass(frozen=True)
class ScenarioSpec:
    """Metadata describing a premade interactive demo scenario."""

    id: str
    name: str
    description: str
    duration_sec: float


SCENARIO_CATALOG: list[ScenarioSpec] = [
    ScenarioSpec(
        id="room_colder",
        name="Room Gets Colder",
        description="Temperature drops from 22.5 C to 12.0 C (< 14 C) so Dona worries you'll catch a cold.",
        duration_sec=30.0,
    ),
    ScenarioSpec(
        id="room_hotter",
        name="Room Gets Hotter",
        description="Temperature climbs from 22.5 C to 42.5 C (> 40 C) so Dona tells you to cool down.",
        duration_sec=30.0,
    ),
    ScenarioSpec(
        id="smoking_curiosity",
        name="Sudden Air Quality Drop (Smoking)",
        description="Gas resistance plunges from 190 kOhm to 38 kOhm, triggering Dona's smoke emergency.",
        duration_sec=30.0,
    ),
    ScenarioSpec(
        id="stale_air",
        name="Gradual Stuffy Room",
        description="Air quality degrades below 35 and humidity climbs to 84% without a smoke spike.",
        duration_sec=30.0,
    ),
    ScenarioSpec(
        id="empty_room",
        name="User Leaves Room (Call-Out)",
        description="mmWave radar flips to EMPTY so Dona calls out to check where you went.",
        duration_sec=25.0,
    ),
    ScenarioSpec(
        id="late_for_class",
        name="Running Late (Punctuality)",
        description="Injects an overdue simulated class reminder while you're still in the room.",
        duration_sec=25.0,
    ),
]

SCENARIO_MAP: dict[str, ScenarioSpec] = {s.id: s for s in SCENARIO_CATALOG}
SIMULATION_NOTICE = "SIMULATION IS RUNNING — THIS IS NOT REAL SENSOR DATA"
_SIM_SCHEDULE_TAG = " (Simulated)"


class ScenarioManager:
    """Runs isolated premade scenarios without corrupting real Arduino/IAQ calibration."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active_spec: Optional[ScenarioSpec] = None
        self._started_mono: float = 0.0
        self._iaq_proc: Optional[BME680IAQProcessor] = None
        self._saved_empty_sec: Optional[float] = None
        self._saved_persist_sec: Optional[float] = None
        self._saved_global_cooldown_sec: Optional[float] = None
        self._state_ref: Optional["DonaStateMachine"] = None
        self._last_step_mono: float = -1.0
        self._cached_reading: Optional[SensorReading] = None
        self._cached_iaq: Optional[IAQAssessment] = None

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._active_spec is not None

    def start(
        self,
        scenario_id: str,
        state: Optional["DonaStateMachine"] = None,
        now_mono: Optional[float] = None,
    ) -> dict[str, Any]:
        spec = SCENARIO_MAP.get(scenario_id)
        if spec is None:
            raise ValueError(f"Unknown scenario_id: {scenario_id}")

        now_m = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            # Clean up any previous simulated state overrides before starting new one
            self._cleanup_state_locked(self._state_ref)

            proc = BME680IAQProcessor(warmup_samples=4)
            for _ in range(4):
                proc.update(make_reading(22.5, 43.0, 1013.2, 190_000.0))

            self._active_spec = spec
            self._started_mono = now_m
            self._iaq_proc = proc
            self._state_ref = state
            self._last_step_mono = -1.0
            self._cached_reading = None
            self._cached_iaq = None

            if state is not None:
                # Reset cooldowns & shorten debounce temporarily so Dona reacts promptly during the demo
                for key in ("temperature", "humidity", "smoke", "air_quality", "empty_room", "punctuality"):
                    state.last_triggered.pop(key, None)
                state.last_any_alert_monotonic = None
                state.condition_since.clear()
                self._saved_persist_sec = state.config.alert_persist_sec
                self._saved_global_cooldown_sec = state.config.global_alert_cooldown_sec
                state.config.alert_persist_sec = 2.0
                state.config.global_alert_cooldown_sec = 5.0

                if spec.id == "empty_room":
                    self._saved_empty_sec = state.config.empty_room_callout_sec
                    state.config.empty_room_callout_sec = 3.0
                    state.empty_room_called_out = False
                    state.last_present_monotonic = now_m
                    state.was_present = True
                elif spec.id == "late_for_class":
                    state.add_schedule_item(f"Class{_SIM_SCHEDULE_TAG}", datetime.now() - timedelta(minutes=3))

        return self.status_dict(now_mono=now_m)

    def stop(self, state: Optional["DonaStateMachine"] = None) -> dict[str, Any]:
        with self._lock:
            self._cleanup_state_locked(state or self._state_ref)
            self._active_spec = None
            self._iaq_proc = None
            self._started_mono = 0.0
            self._state_ref = None
            self._last_step_mono = -1.0
            self._cached_reading = None
            self._cached_iaq = None
        return self.status_dict()

    def _cleanup_state_locked(self, state: Optional["DonaStateMachine"]) -> None:
        if state is None:
            self._saved_empty_sec = None
            self._saved_persist_sec = None
            self._saved_global_cooldown_sec = None
            return
        if self._saved_empty_sec is not None:
            state.config.empty_room_callout_sec = self._saved_empty_sec
            self._saved_empty_sec = None
        if self._saved_persist_sec is not None:
            state.config.alert_persist_sec = self._saved_persist_sec
            self._saved_persist_sec = None
        if self._saved_global_cooldown_sec is not None:
            state.config.global_alert_cooldown_sec = self._saved_global_cooldown_sec
            self._saved_global_cooldown_sec = None
        state.condition_since.clear()
        state.schedule = [item for item in state.schedule if not item.title.endswith(_SIM_SCHEDULE_TAG)]

    def _synthesize_reading_locked(self, spec: ScenarioSpec, elapsed: float) -> SensorReading:
        # Ramp over first 10s (or 6s for sudden smoke drop), then hold at peak
        ramp_sec = 6.0 if spec.id == "smoking_curiosity" else 10.0
        alpha = max(0.0, min(1.0, elapsed / ramp_sec))

        temp = 22.5
        hum = 43.0
        pres = 1013.2
        gas = 190_000.0
        present = True

        if spec.id == "room_colder":
            temp = 22.5 - 10.5 * alpha  # -> 12.0 C (< 14 C)
            hum = 43.0 + 5.0 * alpha
        elif spec.id == "room_hotter":
            temp = 22.5 + 20.0 * alpha  # -> 42.5 C (> 40 C)
            hum = 43.0 - 6.0 * alpha
        elif spec.id == "smoking_curiosity":
            if elapsed < 1.5:
                gas = 190_000.0
            else:
                smoke_alpha = min(1.0, (elapsed - 1.5) / 4.5)
                gas = 190_000.0 - 152_000.0 * smoke_alpha  # -> 38,000 Ohm
            temp = 22.5 + 0.6 * alpha
        elif spec.id == "stale_air":
            slow_alpha = max(0.0, min(1.0, elapsed / 18.0))
            gas = 190_000.0 - 145_000.0 * slow_alpha  # -> 45,000 Ohm (poor IAQ < 35 without tripping sudden smoke plunge)
            hum = 43.0 + 41.0 * slow_alpha  # -> 84% RH (> 80%)
        elif spec.id == "empty_room":
            present = False

        return make_reading(
            temperature_c=round(temp, 2),
            humidity_pct=round(hum, 2),
            pressure_hpa=pres,
            gas_resistance_ohm=round(gas, 1),
            present=present,
        )

    def get_effective(
        self,
        real_reading: Optional[SensorReading],
        real_iaq: Optional[IAQAssessment],
        now_mono: Optional[float] = None,
    ) -> tuple[Optional[SensorReading], Optional[IAQAssessment]]:
        """Return simulated reading/IAQ while active, otherwise passthrough real data."""
        now_m = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            spec = self._active_spec
            if spec is None or self._iaq_proc is None:
                return real_reading, real_iaq

            elapsed = max(0.0, now_m - self._started_mono)
            if elapsed >= spec.duration_sec:
                self._cleanup_state_locked(self._state_ref)
                self._active_spec = None
                self._iaq_proc = None
                self._started_mono = 0.0
                self._state_ref = None
                self._last_step_mono = -1.0
                self._cached_reading = None
                self._cached_iaq = None
                return real_reading, real_iaq

            if self._cached_reading is not None and (now_m - self._last_step_mono) < 0.85:
                return self._cached_reading, self._cached_iaq

            sim_reading = self._synthesize_reading_locked(spec, elapsed)
            sim_iaq = self._iaq_proc.update(sim_reading)
            self._last_step_mono = now_m
            self._cached_reading = sim_reading
            self._cached_iaq = sim_iaq
            return sim_reading, sim_iaq

    def status_dict(self, now_mono: Optional[float] = None) -> dict[str, Any]:
        now_m = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            spec = self._active_spec
            available = [
                {
                    "id": s.id,
                    "name": s.name,
                    "description": s.description,
                    "duration_sec": s.duration_sec,
                }
                for s in SCENARIO_CATALOG
            ]
            if spec is None:
                return {
                    "active": False,
                    "id": None,
                    "name": None,
                    "description": None,
                    "notice": None,
                    "elapsed_sec": 0.0,
                    "duration_sec": 0.0,
                    "progress_pct": 0.0,
                    "available": available,
                }
            elapsed = min(spec.duration_sec, max(0.0, now_m - self._started_mono))
            pct = round((elapsed / spec.duration_sec) * 100.0, 1) if spec.duration_sec > 0 else 100.0
            return {
                "active": True,
                "id": spec.id,
                "name": spec.name,
                "description": spec.description,
                "notice": SIMULATION_NOTICE,
                "elapsed_sec": round(elapsed, 1),
                "duration_sec": spec.duration_sec,
                "progress_pct": pct,
                "available": available,
            }
