"""USB Serial bridge for Arduino Nano (BME680 + HLK-LD2410C) and mock fallback."""

from __future__ import annotations

import glob
import json
import logging
import math
import threading
import time
from abc import ABC, abstractmethod
from typing import Optional

from dona.sensors.iaq import BME680IAQProcessor, IAQAssessment, SensorReading

logger = logging.getLogger(__name__)


def detect_arduino_port() -> Optional[str]:
    """Find likely Arduino Nano USB serial devices across Windows (COM*), macOS, and Linux."""
    excluded = ("bluetooth", "debug-console", "wlan-debug", "airpods")
    keywords = ("arduino", "ch340", "wch", "cp210", "ftdi", "usb serial", "usb-serial", "usbserial", "usbmodem", "ttyusb", "ttyacm")
    try:
        from serial.tools import list_ports

        ports = list(list_ports.comports())
        usb_ports = [
            p
            for p in ports
            if not any(ex in f"{p.device} {p.description}".lower() for ex in excluded)
        ]
        preferred = [
            p.device
            for p in usb_ports
            if any(k in f"{p.device} {p.description} {p.manufacturer}".lower() for k in keywords)
        ]
        if preferred:
            return sorted(preferred)[0]
        # On Windows (COM*) or Linux, allow ports with an actual USB VID
        vid_ports = [p.device for p in usb_ports if getattr(p, "vid", None) is not None]
        if vid_ports:
            return sorted(vid_ports)[0]
    except Exception:
        pass

    patterns = [
        "/dev/cu.usbserial*",
        "/dev/cu.wchusbserial*",
        "/dev/cu.usbmodem*",
        "/dev/ttyUSB*",
        "/dev/ttyACM*",
    ]
    candidates: list[str] = []
    for pattern in patterns:
        candidates.extend(sorted(glob.glob(pattern)))
    return candidates[0] if candidates else None


class SensorBridge(ABC):
    """Common interface for live Arduino Nano and mock sensor streams."""

    def __init__(self, iaq_processor: BME680IAQProcessor | None = None) -> None:
        self.iaq_processor = iaq_processor or BME680IAQProcessor()
        self._lock = threading.Lock()
        self._latest_reading: Optional[SensorReading] = None
        self._latest_iaq: Optional[IAQAssessment] = None
        self._last_error: Optional[str] = None

    @abstractmethod
    def start(self) -> None:
        """Start background acquisition."""

    @abstractmethod
    def stop(self) -> None:
        """Stop background acquisition cleanly."""

    @abstractmethod
    def send_mood(self, mood: str) -> None:
        """Send mood tag to optional Arduino LED ring."""

    def get_latest(self) -> tuple[Optional[SensorReading], Optional[IAQAssessment]]:
        with self._lock:
            return self._latest_reading, self._latest_iaq

    def get_last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error

    def _ingest_reading(self, reading: SensorReading) -> None:
        iaq = self.iaq_processor.update(reading)
        with self._lock:
            self._latest_reading = reading
            self._latest_iaq = iaq
            self._last_error = None


class ArduinoSerialBridge(SensorBridge):
    """Reads 1 Hz JSON telemetry from Arduino Nano over USB Serial."""

    def __init__(
        self,
        port: str = "auto",
        baud: int = 115200,
        iaq_processor: BME680IAQProcessor | None = None,
    ) -> None:
        super().__init__(iaq_processor=iaq_processor)
        self.requested_port = port
        self.baud = baud
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._serial = None
        self._write_lock = threading.Lock()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="arduino-serial", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def send_mood(self, mood: str) -> None:
        ser = self._serial
        if ser is None or not getattr(ser, "is_open", False):
            return
        payload = f"M:{mood.strip().lower()}\n".encode("ascii", errors="ignore")
        try:
            with self._write_lock:
                ser.write(payload)
        except Exception as exc:
            logger.debug("Failed writing LED mood to Arduino: %s", exc)

    def _resolve_port(self) -> Optional[str]:
        if self.requested_port and self.requested_port != "auto":
            return self.requested_port
        return detect_arduino_port()

    def _run_loop(self) -> None:
        try:
            import serial  # type: ignore
        except ImportError:
            with self._lock:
                self._last_error = "pyserial not installed"
            logger.error("pyserial is required for ArduinoSerialBridge.")
            return

        waiting_logged = False
        while not self._stop_event.is_set():
            port = self._resolve_port()
            if not port:
                with self._lock:
                    self._last_error = "No Arduino USB serial port detected"
                if not waiting_logged:
                    logger.info("No Arduino Nano detected on USB; waiting quietly...")
                    waiting_logged = True
                self._stop_event.wait(3.0)
                continue
            waiting_logged = False

            try:
                logger.info("Connecting to Arduino Nano on %s @ %d baud", port, self.baud)
                ser = serial.Serial(port, self.baud, timeout=1.5)
                self._serial = ser
                # Arduino Nano resets when serial opens; allow bootloader settle.
                time.sleep(2.0)
                ser.reset_input_buffer()

                while not self._stop_event.is_set():
                    raw = ser.readline()
                    if not raw:
                        continue
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("{"):
                        continue
                    self._parse_json_line(line)

            except Exception as exc:
                if self._stop_event.is_set():
                    break
                with self._lock:
                    self._last_error = str(exc)
                logger.warning("Arduino serial connection lost (%s); retrying in 2s...", exc)
                if self._serial is not None:
                    try:
                        self._serial.close()
                    except Exception:
                        pass
                    self._serial = None
                self._stop_event.wait(2.0)

    def _parse_json_line(self, line: str) -> None:
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            return

        if "error" in data:
            with self._lock:
                self._last_error = str(data["error"])
            logger.warning("Arduino sensor error: %s", data["error"])
            return

        try:
            reading = SensorReading(
                temperature_c=float(data["t"]),
                humidity_pct=float(data["h"]),
                pressure_hpa=float(data["p"]),
                gas_resistance_ohm=float(data["gas"]),
                present=bool(int(data.get("present", 1))),
                timestamp=time.time(),
            )
            self._ingest_reading(reading)
        except (KeyError, TypeError, ValueError) as exc:
            logger.debug("Malformed telemetry packet %r: %s", line, exc)


class MockSensorBridge(SensorBridge):
    """Simulated BME680 + HLK-LD2410C sensor bridge for offline Mac development."""

    def __init__(self, warmup_samples: int = 5) -> None:
        super().__init__(iaq_processor=BME680IAQProcessor(warmup_samples=warmup_samples))
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._override_temp: Optional[float] = None
        self._override_humidity: Optional[float] = None
        self._override_gas: Optional[float] = None
        self._override_present: bool = True
        self._tick = 0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        # Seed immediate first reading so callers don't block at startup
        self._emit_once()
        self._thread = threading.Thread(target=self._run_loop, name="mock-sensors", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)

    def send_mood(self, mood: str) -> None:
        logger.debug("[MockArduino] LED Ring -> %s", mood)

    def simulate_smoke(self, active: bool = True) -> None:
        self._override_gas = 42_000.0 if active else None

    def simulate_hot(self, active: bool = True) -> None:
        self._override_temp = 29.5 if active else None

    def simulate_present(self, present: bool) -> None:
        self._override_present = present

    def _emit_once(self) -> None:
        t = self._tick
        self._tick += 1
        temp = self._override_temp if self._override_temp is not None else 22.8 + 0.3 * math.sin(t / 20.0)
        hum = self._override_humidity if self._override_humidity is not None else 44.0 + 1.2 * math.cos(t / 25.0)
        gas = self._override_gas if self._override_gas is not None else 185_000.0 + 3_000.0 * math.sin(t / 15.0)
        reading = SensorReading(
            temperature_c=round(temp, 2),
            humidity_pct=round(hum, 2),
            pressure_hpa=1013.2,
            gas_resistance_ohm=round(gas, 1),
            present=self._override_present,
            timestamp=time.time(),
        )
        self._ingest_reading(reading)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            time.sleep(1.0)
            if self._stop_event.is_set():
                break
            self._emit_once()
