"""FastAPI REST + WebSocket Admin Panel server for Dona."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from dona.sensors.serial_bridge import MockSensorBridge
from dona.web.telemetry import TelemetryHub

logger = logging.getLogger(__name__)

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"


class ChatPayload(BaseModel):
    text: str


class GesturePayload(BaseModel):
    name: str


class MoodPayload(BaseModel):
    mood: str


class SchedulePayload(BaseModel):
    title: str
    in_minutes: float = 5.0


class ThresholdsPayload(BaseModel):
    temp_low_c: float | None = None
    temp_high_c: float | None = None
    humidity_low: float | None = None
    humidity_high: float | None = None
    iaq_warn_threshold: float | None = None
    hydration_interval_min: float | None = None
    empty_room_callout_sec: float | None = None


class MockPayload(BaseModel):
    action: str


class ScenarioStartPayload(BaseModel):
    scenario_id: str


class WakePayload(BaseModel):
    enabled: bool | None = None
    action: str | None = None


class SerialControlPayload(BaseModel):
    action: str | None = None  # pause | resume
    port: str | None = None


class SensorIngestPayload(BaseModel):
    t: float
    h: float
    p: float = 1013.2
    gas: float = 185000.0
    present: int | bool = 1


def create_admin_app(runtime: Any, hub: TelemetryHub) -> FastAPI:
    """Build the FastAPI admin application bound to a live DonaRuntime."""
    app = FastAPI(title="Dona Care Station Admin", version="0.2.0")

    def _snapshot() -> dict[str, Any]:
        return hub.build_snapshot(
            sensors=runtime.sensors,
            state=runtime.state,
            weather=runtime.weather.latest,
            config=runtime.config,
            scenarios=getattr(runtime, "scenarios", None),
            wake_gate=getattr(runtime, "wake_gate", None),
        )

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        if not STATIC_INDEX.exists():
            raise HTTPException(status_code=404, detail="Admin UI index.html not found")
        return HTMLResponse(STATIC_INDEX.read_text(encoding="utf-8"))

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        return _snapshot()

    @app.websocket("/ws")
    async def websocket_stream(ws: WebSocket) -> None:
        await ws.accept()
        try:
            while True:
                await ws.send_json(_snapshot())
                await asyncio.sleep(1.0)
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            logger.debug("Admin WebSocket closed: %s", exc)

    @app.post("/api/chat")
    async def post_chat(payload: ChatPayload) -> dict[str, Any]:
        text = payload.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Empty text")
        reply = await runtime.handle_web_chat(text)
        return {"ok": True, "reply": reply, "mood": runtime.state.current_mood}

    @app.post("/api/gesture")
    async def post_gesture(payload: GesturePayload) -> dict[str, Any]:
        await asyncio.to_thread(runtime.robot.gesture, payload.name)
        hub.add_event("gesture", f"Triggered Reachy Mini gesture: {payload.name}")
        return {"ok": True, "gesture": payload.name}

    @app.post("/api/mood")
    async def post_mood(payload: MoodPayload) -> dict[str, Any]:
        mood = payload.mood.strip().lower()
        if mood not in ("calm", "worried", "anxious", "scolding", "smoke", "listening"):
            raise HTTPException(status_code=400, detail="Unsupported mood")
        if mood in ("calm", "worried", "anxious", "scolding"):
            runtime.state.current_mood = mood
        runtime.sensors.send_mood(mood)
        hub.add_event("mood", f"Mood manually set to {mood}")
        return {"ok": True, "mood": mood}

    @app.post("/api/hydration/reset")
    async def reset_hydration() -> dict[str, Any]:
        runtime.state.process_user_acknowledgement("I drank water")
        hub.add_event("hydration", "Hydration timer & escalation reset via Admin UI")
        return {"ok": True, "minutes_since_hydration": 0.0}

    @app.post("/api/schedule")
    async def add_schedule(payload: SchedulePayload) -> dict[str, Any]:
        title = payload.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="Title required")
        due_at = datetime.now() + timedelta(minutes=float(payload.in_minutes))
        runtime.state.add_schedule_item(title, due_at)
        hub.add_event("schedule", f"Added reminder '{title}' in {payload.in_minutes:.0f} min")
        return {"ok": True, "title": title, "due_at": due_at.strftime("%H:%M")}

    @app.post("/api/schedule/{idx}/ack")
    async def ack_schedule(idx: int) -> dict[str, Any]:
        if idx < 0 or idx >= len(runtime.state.schedule):
            raise HTTPException(status_code=404, detail="Schedule item not found")
        runtime.state.schedule[idx].acknowledged = True
        runtime.state.escalation_levels.pop("punctuality", None)
        hub.add_event("schedule", f"Acknowledged '{runtime.state.schedule[idx].title}'")
        return {"ok": True}

    @app.post("/api/thresholds")
    async def update_thresholds(payload: ThresholdsPayload) -> dict[str, Any]:
        cfg = runtime.config
        for field in (
            "temp_low_c",
            "temp_high_c",
            "humidity_low",
            "humidity_high",
            "iaq_warn_threshold",
            "hydration_interval_min",
            "empty_room_callout_sec",
        ):
            val = getattr(payload, field)
            if val is not None:
                setattr(cfg, field, float(val))
        hub.add_event("config", "Updated monitoring thresholds from Admin UI")
        return {"ok": True}

    @app.post("/api/mock")
    async def control_mock(payload: MockPayload) -> dict[str, Any]:
        if not isinstance(runtime.sensors, MockSensorBridge):
            raise HTTPException(status_code=400, detail="Mock controls only active with --mock-sensors")
        act = payload.action.strip().lower()
        if act == "smoke_on":
            runtime.sensors.simulate_smoke(True)
        elif act == "smoke_off":
            runtime.sensors.simulate_smoke(False)
        elif act == "hot_on":
            runtime.sensors.simulate_hot(True)
        elif act == "hot_off":
            runtime.sensors.simulate_hot(False)
        elif act == "away":
            runtime.sensors.simulate_present(False)
        elif act == "back":
            runtime.sensors.simulate_present(True)
        else:
            raise HTTPException(status_code=400, detail=f"Unknown mock action: {act}")
        hub.add_event("mock", f"Mock sensor action: {act}", level="warn" if "on" in act or act == "away" else "info")
        return {"ok": True, "action": act}

    @app.post("/api/scenario/start")
    async def start_scenario(payload: ScenarioStartPayload) -> dict[str, Any]:
        try:
            status = runtime.scenarios.start(payload.scenario_id, state=runtime.state)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        hub.add_event(
            "simulation",
            f"SIMULATION STARTED (NOT REAL DATA): {status['name']}",
            level="warn",
        )
        return {"ok": True, "simulation": status}

    @app.post("/api/scenario/stop")
    async def stop_scenario() -> dict[str, Any]:
        status = runtime.scenarios.stop(state=runtime.state)
        hub.add_event("simulation", "Simulation stopped — returned to real sensor data.")
        return {"ok": True, "simulation": status}

    @app.post("/api/wake")
    async def control_wake(payload: WakePayload) -> dict[str, Any]:
        gate = runtime.wake_gate
        if payload.enabled is not None:
            gate.set_enabled(payload.enabled)
            hub.add_event("wake", f"Wake-word gate {'enabled' if payload.enabled else 'disabled (always listening)'}.")
        if payload.action:
            act = payload.action.strip().lower()
            if act == "wake":
                gate.mark_wake_only()
                hub.add_event("wake", "Dona woken up manually from Admin UI.")
            elif act == "sleep":
                gate.sleep()
                hub.add_event("wake", "Dona put to sleep from Admin UI.")
            else:
                raise HTTPException(status_code=400, detail=f"Unknown wake action: {act}")
        return {"ok": True, "wake": gate.status_dict()}

    @app.get("/api/sensor/latest")
    async def get_sensor_latest() -> dict[str, Any]:
        snap = _snapshot()
        return {"sensor": snap["sensor"], "iaq": snap["iaq"], "serial": snap["serial"]}

    @app.post("/api/sensor/ingest")
    async def ingest_sensor_reading(payload: SensorIngestPayload) -> dict[str, Any]:
        reading = runtime.sensors.ingest_external(payload.model_dump())
        r, iaq = runtime.sensors.get_latest()
        hub.record_sample(r, iaq)
        return {
            "ok": True,
            "temperature_c": reading.temperature_c,
            "serial": runtime.sensors.get_serial_status(),
        }

    @app.post("/api/serial/control")
    async def control_serial(payload: SerialControlPayload) -> dict[str, Any]:
        if payload.port is not None:
            runtime.sensors.set_port(payload.port)
            hub.add_event("serial", f"Arduino serial target port set to {payload.port}")
        if payload.action:
            act = payload.action.strip().lower()
            if act == "pause":
                runtime.sensors.pause()
                hub.add_event("serial", "Arduino serial paused — COM port released.", level="warn")
            elif act == "resume":
                runtime.sensors.resume()
                hub.add_event("serial", "Arduino serial resumed.")
            else:
                raise HTTPException(status_code=400, detail=f"Unknown serial action: {act}")
        return {"ok": True, "serial": runtime.sensors.get_serial_status()}

    return app
