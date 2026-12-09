"""PC-side IAQ & smoke detection from raw BME680 gas resistance and humidity."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import time


@dataclass
class SensorReading:
    """Single telemetry packet from Arduino Nano (BME680 + HLK-LD2410C)."""

    temperature_c: float
    humidity_pct: float
    pressure_hpa: float
    gas_resistance_ohm: float
    present: bool
    timestamp: float


@dataclass
class IAQAssessment:
    """Processed air quality score and smoke hazard assessment."""

    iaq_score: float  # 0 (hazardous) .. 100 (cleanest)
    label: str  # calibrating | excellent | good | moderate | poor | hazardous
    gas_baseline_ohm: float
    smoke_alert: bool
    is_calibrated: bool


class BME680IAQProcessor:
    """Computes an IAQ score (0-100) and sudden-drop smoke alert on the host PC.

    Arduino Nano forwards raw BME680 gas resistance because Bosch BSEC exceeds
    the ATmega328P's 2 KB SRAM. This processor maintains a burn-in / clean-air
    baseline and combines gas ratio (75%) with humidity comfort (25%).
    """

    def __init__(
        self,
        warmup_samples: int = 30,
        max_baseline_samples: int = 300,
        hum_reference: float = 40.0,
        smoke_drop_ratio: float = 0.62,
        min_clean_gas_for_smoke: float = 20_000.0,
    ) -> None:
        self.warmup_samples = warmup_samples
        self.max_baseline_samples = max_baseline_samples
        self.hum_reference = hum_reference
        self.smoke_drop_ratio = smoke_drop_ratio
        self.min_clean_gas_for_smoke = min_clean_gas_for_smoke

        self._warmup_buffer: list[float] = []
        self._recent_gas: deque[float] = deque(maxlen=15)
        self._baseline_samples: int = 0
        self.gas_baseline: float = 0.0
        self._hum_weighting: float = 0.25

    @property
    def is_calibrated(self) -> bool:
        return len(self._warmup_buffer) >= self.warmup_samples and self.gas_baseline > 0

    def update(self, reading: SensorReading) -> IAQAssessment:
        """Ingest a new SensorReading and return updated IAQAssessment."""
        gas = max(float(reading.gas_resistance_ohm), 1.0)
        hum = float(reading.humidity_pct)

        self._recent_gas.append(gas)

        if len(self._warmup_buffer) < self.warmup_samples:
            self._warmup_buffer.append(gas)
            # Use top-half average once enough samples accumulate so early heater
            # ramp-up spikes/dips don't skew the clean-air baseline too low.
            ordered = sorted(self._warmup_buffer)
            top_half = ordered[len(ordered) // 2 :]
            self.gas_baseline = sum(top_half) / len(top_half)
            self._baseline_samples = len(self._warmup_buffer)

            if len(self._warmup_buffer) < self.warmup_samples:
                return IAQAssessment(
                    iaq_score=75.0,
                    label="calibrating",
                    gas_baseline_ohm=self.gas_baseline,
                    smoke_alert=False,
                    is_calibrated=False,
                )
        else:
            # Slowly adapt baseline upward in cleaner air during initial 5-minute window,
            # and very gently track upward drift afterward so clean rooms stay calibrated.
            if gas > self.gas_baseline:
                alpha = 0.08 if self._baseline_samples < self.max_baseline_samples else 0.02
                self.gas_baseline = (1.0 - alpha) * self.gas_baseline + alpha * gas
            self._baseline_samples += 1

        # Humidity score (0..25): optimal at 40% RH, drops linearly outside 38-42%
        hum_offset = hum - self.hum_reference
        if hum_offset > 0:
            hum_score = (100.0 - hum_offset * 100.0 / (100.0 - self.hum_reference)) * self._hum_weighting
        else:
            hum_score = (100.0 + hum_offset * 100.0 / self.hum_reference) * self._hum_weighting
        hum_score = max(0.0, min(self._hum_weighting * 100.0, hum_score))

        # Gas score (0..75): higher gas resistance = cleaner air
        gas_ratio = min(1.0, gas / max(self.gas_baseline, 1.0))
        gas_score = gas_ratio * (1.0 - self._hum_weighting) * 100.0

        iaq_score = round(max(0.0, min(100.0, hum_score + gas_score)), 1)

        # Sudden VOC/smoke plunge detection over short ~15s window
        short_max = max(self._recent_gas) if self._recent_gas else gas
        smoke_alert = (
            len(self._recent_gas) >= 4
            and short_max >= self.min_clean_gas_for_smoke
            and gas < short_max * self.smoke_drop_ratio
        ) or (gas < self.gas_baseline * 0.40 and self.gas_baseline >= self.min_clean_gas_for_smoke)

        label = self._classify(iaq_score, smoke_alert)
        return IAQAssessment(
            iaq_score=iaq_score,
            label=label,
            gas_baseline_ohm=round(self.gas_baseline, 1),
            smoke_alert=smoke_alert,
            is_calibrated=True,
        )

    @staticmethod
    def _classify(score: float, smoke_alert: bool) -> str:
        if smoke_alert or score < 25.0:
            return "hazardous"
        if score < 45.0:
            return "poor"
        if score < 65.0:
            return "moderate"
        if score < 82.0:
            return "good"
        return "excellent"


def compensate_bme680_temp_humidity(
    raw_temp_c: float,
    raw_humidity_pct: float,
    temp_offset_c: float,
    *,
    uptime_sec: float | None = None,
    warmup_tau_sec: float = 180.0,
) -> tuple[float, float, float]:
    """Compensate BME680 self-heating on temperature and re-compute RH% via Magnus-Tetens.

    Applies an exponential thermal warm-up ramp for negative cooling offsets when device
    uptime is known, then preserves actual water vapor pressure across the temperature shift.
    """
    raw_h = max(0.0, min(100.0, float(raw_humidity_pct)))
    raw_t = float(raw_temp_c)
    offset = float(temp_offset_c)

    if abs(offset) < 1e-6:
        return (round(raw_t, 2), round(raw_h, 2), 0.0)

    if offset < 0.0 and uptime_sec is not None and warmup_tau_sec > 0.0:
        ramp = 1.0 - math.exp(-max(0.0, float(uptime_sec)) / float(warmup_tau_sec))
        applied_offset = offset * ramp
    else:
        applied_offset = offset

    corrected_temp = raw_t + applied_offset
    a, b = 17.625, 243.04
    exp_arg = (a * raw_t / (b + raw_t)) - (a * corrected_temp / (b + corrected_temp))
    corrected_hum = max(0.0, min(100.0, raw_h * math.exp(exp_arg)))
    return (round(corrected_temp, 2), round(corrected_hum, 2), round(applied_offset, 2))


def make_reading(
    temperature_c: float,
    humidity_pct: float,
    pressure_hpa: float,
    gas_resistance_ohm: float,
    present: bool = True,
    timestamp: float | None = None,
) -> SensorReading:
    """Convenience factory for tests and mock sensors."""
    return SensorReading(
        temperature_c=temperature_c,
        humidity_pct=humidity_pct,
        pressure_hpa=pressure_hpa,
        gas_resistance_ohm=gas_resistance_ohm,
        present=present,
        timestamp=time.time() if timestamp is None else timestamp,
    )
