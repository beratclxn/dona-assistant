"""PC-side IAQ & smoke detection from ENS160+AHT21 or raw BME680 sensor telemetry."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import time
from typing import Optional

_ENS_VALIDITY_LABELS: dict[int, str] = {
    0: "normal",
    1: "warm-up",
    2: "initial_startup",
    3: "invalid",
}
_UBA_AQI_SCORES: dict[int, float] = {
    1: 95.0,
    2: 78.0,
    3: 55.0,
    4: 32.0,
    5: 12.0,
}
_TVOC_SEGMENTS: tuple[tuple[float, float, float, float], ...] = (
    (0.0, 65.0, 100.0, 85.0),
    (65.0, 220.0, 85.0, 65.0),
    (220.0, 660.0, 65.0, 40.0),
    (660.0, 2200.0, 40.0, 15.0),
    (2200.0, 5000.0, 15.0, 0.0),
)
_ECO2_SEGMENTS: tuple[tuple[float, float, float, float], ...] = (
    (400.0, 600.0, 100.0, 85.0),
    (600.0, 1000.0, 85.0, 65.0),
    (1000.0, 1500.0, 65.0, 40.0),
    (1500.0, 2500.0, 40.0, 15.0),
    (2500.0, 5000.0, 15.0, 0.0),
)


def _piecewise_score(value: float, segments: tuple[tuple[float, float, float, float], ...]) -> float:
    """Linearly interpolate a 0..100 score across piecewise pollutant concentration bands."""
    if value <= segments[0][0]:
        return segments[0][2]
    for lo, hi, s_lo, s_hi in segments:
        if value <= hi:
            ratio = (value - lo) / max(hi - lo, 1e-6)
            return max(0.0, min(100.0, s_lo + ratio * (s_hi - s_lo)))
    return max(0.0, min(100.0, segments[-1][3]))


@dataclass
class SensorReading:
    """Single telemetry packet from Arduino Nano (ENS160+AHT21 or BME680 + HLK-LD2410C)."""

    temperature_c: float
    humidity_pct: float
    pressure_hpa: float
    gas_resistance_ohm: float
    present: bool
    timestamp: float
    sensor_type: str = "bme680"
    aqi: Optional[int] = None
    tvoc_ppb: Optional[int] = None
    eco2_ppm: Optional[int] = None
    ens_validity: Optional[int] = None


@dataclass
class IAQAssessment:
    """Processed air quality score and smoke hazard assessment."""

    iaq_score: float  # 0 (hazardous) .. 100 (cleanest)
    label: str  # calibrating | excellent | good | moderate | poor | hazardous
    gas_baseline_ohm: float
    smoke_alert: bool
    is_calibrated: bool
    tvoc_ppb: Optional[int] = None
    eco2_ppm: Optional[int] = None
    aqi_uba: Optional[int] = None
    validity_label: Optional[str] = None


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
        self._recent_tvoc: deque[float] = deque(maxlen=15)
        self._baseline_samples: int = 0
        self.gas_baseline: float = 0.0
        self._hum_weighting: float = 0.25

    @property
    def is_calibrated(self) -> bool:
        return len(self._warmup_buffer) >= self.warmup_samples and self.gas_baseline > 0

    def _update_ens160(self, reading: SensorReading) -> IAQAssessment:
        tvoc = max(0, int(reading.tvoc_ppb or 0))
        eco2 = max(400, int(reading.eco2_ppm if reading.eco2_ppm is not None else 400))
        aqi = int(reading.aqi) if reading.aqi is not None else None
        v_code = reading.ens_validity
        v_label = _ENS_VALIDITY_LABELS.get(v_code, "normal") if v_code is not None else "normal"

        if v_code == 3 or (v_code in (1, 2) and tvoc <= 0 and eco2 <= 400 and not aqi):
            return IAQAssessment(
                iaq_score=75.0,
                label="calibrating",
                gas_baseline_ohm=0.0,
                smoke_alert=False,
                is_calibrated=False,
                tvoc_ppb=tvoc,
                eco2_ppm=eco2,
                aqi_uba=aqi,
                validity_label=v_label,
            )

        tvoc_score = _piecewise_score(float(tvoc), _TVOC_SEGMENTS)
        eco2_score = _piecewise_score(float(eco2), _ECO2_SEGMENTS)
        if aqi in _UBA_AQI_SCORES:
            iaq_score = round(0.50 * tvoc_score + 0.30 * eco2_score + 0.20 * _UBA_AQI_SCORES[aqi], 1)
        else:
            iaq_score = round(0.62 * tvoc_score + 0.38 * eco2_score, 1)

        self._recent_tvoc.append(float(tvoc))
        smoke_alert = (tvoc >= 1200) or (
            len(self._recent_tvoc) >= 4
            and (tvoc - min(self._recent_tvoc)) >= 500
            and tvoc >= 750
        )
        is_calibrated = (v_code in (None, 0)) or smoke_alert
        label = self._classify(iaq_score, smoke_alert)
        return IAQAssessment(
            iaq_score=iaq_score,
            label=label,
            gas_baseline_ohm=0.0,
            smoke_alert=smoke_alert,
            is_calibrated=is_calibrated,
            tvoc_ppb=tvoc,
            eco2_ppm=eco2,
            aqi_uba=aqi,
            validity_label=v_label,
        )

    def update(self, reading: SensorReading) -> IAQAssessment:
        """Ingest a new SensorReading and return updated IAQAssessment."""
        if reading.sensor_type == "ens160_aht21" or reading.tvoc_ppb is not None:
            return self._update_ens160(reading)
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


def make_reading(
    temperature_c: float,
    humidity_pct: float,
    pressure_hpa: float = 1013.2,
    gas_resistance_ohm: float = 185_000.0,
    present: bool = True,
    timestamp: float | None = None,
    *,
    sensor_type: str = "bme680",
    aqi: Optional[int] = None,
    tvoc_ppb: Optional[int] = None,
    eco2_ppm: Optional[int] = None,
    ens_validity: Optional[int] = None,
) -> SensorReading:
    """Convenience factory for tests and mock sensors."""
    return SensorReading(
        temperature_c=temperature_c,
        humidity_pct=humidity_pct,
        pressure_hpa=pressure_hpa,
        gas_resistance_ohm=gas_resistance_ohm,
        present=present,
        timestamp=time.time() if timestamp is None else timestamp,
        sensor_type=sensor_type,
        aqi=aqi,
        tvoc_ppb=tvoc_ppb,
        eco2_ppm=eco2_ppm,
        ens_validity=ens_validity,
    )


IAQProcessor = BME680IAQProcessor
