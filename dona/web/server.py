"""FastAPI REST + WebSocket Admin Panel server for Dona."""

from __future__ import annotations

import asyncio
import csv
from datetime import datetime, timedelta
import io
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

from dona.sensors.serial_bridge import MockSensorBridge, list_all_serial_ports
from dona.web.telemetry import TelemetryHub

logger = logging.getLogger(__name__)

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"


class ChatPayload(BaseModel):
    text: str


class GesturePayload(BaseModel):
    name: str


class ExpressionPayload(BaseModel):
    category: str
    event_type: str | None = None
    step: int | None = None
    extra_categories: list[str] | None = None
    force: bool = False


class ExpressionIdlePayload(BaseModel):
    enabled: bool


class ExpressionResetPayload(BaseModel):
    category: str


class FaceTrackingPayload(BaseModel):
    enabled: bool


class MoodPayload(BaseModel):
    mood: str


class SchedulePayload(BaseModel):
    title: str
    in_minutes: float = 5.0


class ThresholdsPayload(BaseModel):
    temp_low_c: float | None = None
    temp_high_c: float | None = None
    temp_offset_c: float | None = None
    humidity_low: float | None = None
    humidity_high: float | None = None
    iaq_warn_threshold: float | None = None
    hydration_interval_min: float | None = None
    empty_room_callout_sec: float | None = None
    alert_persist_sec: float | None = None
    global_alert_cooldown_sec: float | None = None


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


class MicMutePayload(BaseModel):
    muted: bool


class PuppetSpeakPayload(BaseModel):
    text: str
    mood: str = "calm"
    gesture: str | None = None


class TTSSwitchPayload(BaseModel):
    backend: str
    voice: str


class LLMSwitchPayload(BaseModel):
    backend: str
    model: str


class LLMConfigPayload(BaseModel):
    temperature: float | None = None
    max_tokens: int | None = None
    max_sentences: int | None = None
    extra_instructions: str | None = None


class ProactiveControlPayload(BaseModel):
    muted: bool | None = None
    action: str | None = None  # reset_cooldowns


class RobotPosePayload(BaseModel):
    pitch: float = 0.0
    yaw: float = 0.0
    roll: float = 0.0
    left_ant: float = 8.0
    right_ant: float = 8.0
    duration: float = 0.35


class RobotPowerPayload(BaseModel):
    action: str  # wake_up | sleep


class AlarmCreatePayload(BaseModel):
    label: str = "Alarm"
    time_hm: str | None = None
    in_minutes: float | None = None


class AlarmSnoozePayload(BaseModel):
    minutes: int = 5


class CalendarFolderPayload(BaseModel):
    folder: str


class CalendarUploadPayload(BaseModel):
    filename: str
    content: str


def create_admin_app(runtime: Any, hub: TelemetryHub) -> FastAPI:
    """Build the FastAPI admin application bound to a live DonaRuntime."""
    app = FastAPI(title="Dona Care Station Admin", version="0.3.0")

    def _snapshot() -> dict[str, Any]:
        return hub.build_snapshot(
            sensors=runtime.sensors,
            state=runtime.state,
            weather=runtime.weather.latest,
            config=runtime.config,
            scenarios=getattr(runtime, "scenarios", None),
            wake_gate=getattr(runtime, "wake_gate", None),
            vad=getattr(runtime, "vad", None),
            robot=getattr(runtime, "robot", None),
            last_stt=getattr(runtime, "last_stt_info", None),
            llm=getattr(runtime, "llm", None),
            alarms=getattr(runtime, "alarms", None),
            calendar=getattr(runtime, "calendar", None),
            expressions=getattr(runtime, "expressions", None),
            face_tracker=getattr(runtime, "face_tracker", None),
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

    @app.post("/api/expression")
    async def post_expression(payload: ExpressionPayload) -> dict[str, Any]:
        mgr = getattr(runtime, "expressions", None)
        if mgr is None:
            raise HTTPException(status_code=503, detail="ExpressionManager not initialized")
        try:
            res = mgr.play(
                payload.category,
                patience=getattr(runtime.state, "patience", None),
                event_type=payload.event_type,
                step=payload.step,
                extra_categories=payload.extra_categories,
                force=bool(payload.force),
            )
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        hub.add_event("expression", f"Expression '{payload.category}' -> {res.moves}")
        return {
            "ok": res.accepted,
            "category": res.category,
            "moves": res.moves,
            "priority": res.priority,
            "preempted": res.preempted,
            "reason": res.reason,
        }

    @app.post("/api/expression/stop")
    async def stop_expression() -> dict[str, Any]:
        mgr = getattr(runtime, "expressions", None)
        if mgr is None:
            raise HTTPException(status_code=503, detail="ExpressionManager not initialized")
        mgr.stop()
        hub.add_event("expression", "Stopped active Reachy Mini expression.")
        return {"ok": True, "expression": mgr.get_status()}

    @app.post("/api/expression/idle")
    async def toggle_expression_idle(payload: ExpressionIdlePayload) -> dict[str, Any]:
        mgr = getattr(runtime, "expressions", None)
        if mgr is None:
            raise HTTPException(status_code=503, detail="ExpressionManager not initialized")
        if payload.enabled:
            mgr.start_idle()
        else:
            mgr.stop_idle()
        hub.add_event("expression", f"Auto-idle motion {'enabled' if payload.enabled else 'paused'} from Admin UI.")
        return {"ok": True, "expression": mgr.get_status()}

    @app.post("/api/expression/reset")
    async def reset_expression_escalation(payload: ExpressionResetPayload) -> dict[str, Any]:
        mgr = getattr(runtime, "expressions", None)
        if mgr is None:
            raise HTTPException(status_code=503, detail="ExpressionManager not initialized")
        cat = payload.category.strip()
        if not cat:
            raise HTTPException(status_code=400, detail="Category required")
        mgr.reset_escalation(cat)
        hub.add_event("expression", f"Reset expression escalation for '{cat}'.")
        return {"ok": True, "expression": mgr.get_status()}

    @app.post("/api/face_tracking")
    async def toggle_face_tracking(payload: FaceTrackingPayload) -> dict[str, Any]:
        ft = getattr(runtime, "face_tracker", None)
        if ft is None:
            raise HTTPException(status_code=503, detail="FaceTracker not initialized")
        ft.set_enabled(bool(payload.enabled))
        hub.add_event(
            "vision",
            f"Face tracking {'enabled' if payload.enabled else 'paused'} from Admin UI.",
        )
        return {"ok": True, "face_tracking": ft.get_status()}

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

    @app.post("/api/alarms")
    async def create_alarm(payload: AlarmCreatePayload) -> dict[str, Any]:
        label = payload.label.strip() or "Alarm"
        if payload.time_hm:
            m = payload.time_hm.strip().split(":")
            if len(m) != 2 or not m[0].isdigit() or not m[1].isdigit():
                raise HTTPException(status_code=400, detail="Invalid time_hm format (expected HH:MM)")
            hour, minute = int(m[0]), int(m[1])
            if hour < 0 or hour > 23 or minute < 0 or minute > 59:
                raise HTTPException(status_code=400, detail="Hour/minute out of range")
            item = runtime.alarms.add_alarm_at(hour, minute, label=label)
        elif payload.in_minutes is not None:
            if float(payload.in_minutes) <= 0:
                raise HTTPException(status_code=400, detail="in_minutes must be positive")
            item = runtime.alarms.add_timer(float(payload.in_minutes), label=label)
        else:
            raise HTTPException(status_code=400, detail="Provide either time_hm or in_minutes")
        hub.add_event("alarm", f"Created alarm '{item.label}' at {item.trigger_at.strftime('%H:%M')}")
        return {"ok": True, "alarm": item.to_dict()}

    @app.post("/api/alarms/stop_all")
    async def stop_all_alarms() -> dict[str, Any]:
        stopped = runtime.alarms.dismiss_alarm()
        runtime.state.current_mood = "calm"
        runtime.sensors.send_mood("calm")
        if stopped and getattr(runtime, "expressions", None) is not None:
            runtime.expressions.reset_escalation("morning_alarm")
            runtime.expressions.play("obeyed", patience=getattr(runtime.state, "patience", None))
        hub.add_event("alarm", f"Stopped {len(stopped)} ringing alarm(s) from Admin UI")
        return {"ok": True, "stopped": len(stopped)}

    @app.post("/api/alarms/{alarm_id}/stop")
    async def stop_alarm(alarm_id: str) -> dict[str, Any]:
        stopped = runtime.alarms.dismiss_alarm(alarm_id)
        if not stopped:
            raise HTTPException(status_code=404, detail="Alarm not found")
        if not runtime.alarms.has_ringing():
            runtime.state.current_mood = "calm"
            runtime.sensors.send_mood("calm")
            if getattr(runtime, "expressions", None) is not None:
                runtime.expressions.reset_escalation("morning_alarm")
                runtime.expressions.play("obeyed", patience=getattr(runtime.state, "patience", None))
        hub.add_event("alarm", f"Dismissed alarm '{stopped[0].label}'")
        return {"ok": True}

    @app.post("/api/alarms/{alarm_id}/snooze")
    async def snooze_alarm(alarm_id: str, payload: AlarmSnoozePayload) -> dict[str, Any]:
        snoozed = runtime.alarms.snooze_alarm(alarm_id, minutes=payload.minutes)
        if not snoozed:
            raise HTTPException(status_code=404, detail="Alarm not found")
        if hasattr(runtime.state, "adjust_patience"):
            runtime.state.adjust_patience(-10)
        if not runtime.alarms.has_ringing():
            runtime.state.current_mood = "calm"
            runtime.sensors.send_mood("calm")
        hub.add_event("alarm", f"Snoozed alarm '{snoozed[0].label}' by {payload.minutes}m")
        return {"ok": True, "alarm": snoozed[0].to_dict()}

    @app.delete("/api/alarms/{alarm_id}")
    async def delete_alarm(alarm_id: str) -> dict[str, Any]:
        removed = runtime.alarms.remove_alarm(alarm_id)
        if not removed:
            raise HTTPException(status_code=404, detail="Alarm not found")
        hub.add_event("alarm", f"Deleted alarm {alarm_id}")
        return {"ok": True}

    @app.post("/api/calendar/folder")
    async def set_calendar_folder(payload: CalendarFolderPayload) -> dict[str, Any]:
        res = runtime.calendar.set_folder(payload.folder, state=runtime.state)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Invalid folder"))
        cal = res["calendar"]
        hub.add_event(
            "calendar",
            f"ICS calendar folder set: {cal['folder'] or 'disabled'} ({cal['events_count']} events)",
        )
        return res

    @app.post("/api/calendar/sync")
    async def sync_calendar() -> dict[str, Any]:
        res = runtime.calendar.sync(runtime.state)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Sync failed"))
        cal = res["calendar"]
        hub.add_event("calendar", f"Synced ICS calendar ({cal['files_count']} files, {cal['events_count']} events)")
        return res

    @app.post("/api/calendar/upload")
    async def upload_calendar_file(payload: CalendarUploadPayload) -> dict[str, Any]:
        res = runtime.calendar.upload_ics(payload.filename, payload.content, state=runtime.state)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "Upload failed"))
        cal = res["calendar"]
        hub.add_event("calendar", f"Loaded ICS file '{res['filename']}' ({cal['events_count']} event(s) in next 48h)")
        return res

    @app.delete("/api/calendar/files/{filename}")
    async def delete_calendar_file(filename: str) -> dict[str, Any]:
        res = runtime.calendar.delete_ics(filename, state=runtime.state)
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error", "File not found"))
        hub.add_event("calendar", f"Removed ICS file '{filename}'")
        return res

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
            "alert_persist_sec",
            "global_alert_cooldown_sec",
        ):
            val = getattr(payload, field)
            if val is not None:
                setattr(cfg, field, float(val))
        if payload.temp_offset_c is not None:
            offset = max(-15.0, min(15.0, float(payload.temp_offset_c)))
            cfg.temp_offset_c = offset
            runtime.sensors.set_temp_offset(offset)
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

    @app.get("/api/serial/ports")
    async def get_serial_ports() -> dict[str, Any]:
        ports = await asyncio.to_thread(list_all_serial_ports)
        return {"ports": ports, "active": runtime.sensors.get_serial_status()}

    @app.post("/api/audio/mute")
    async def set_mic_mute(payload: MicMutePayload) -> dict[str, Any]:
        runtime.vad.set_user_muted(payload.muted)
        hub.add_event("audio", f"Microphone {'muted' if payload.muted else 'unmuted'} from Admin UI.", level="warn" if payload.muted else "info")
        return {"ok": True, "user_muted": runtime.vad.status_dict()["user_muted"]}

    @app.post("/api/puppet/speak")
    async def puppet_speak(payload: PuppetSpeakPayload) -> dict[str, Any]:
        text = payload.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Text required")
        return await runtime.handle_puppet_speak(text, mood=payload.mood, gesture=payload.gesture)

    @app.post("/api/tts/switch")
    async def switch_tts(payload: TTSSwitchPayload) -> dict[str, Any]:
        res = await runtime.switch_tts(payload.backend, payload.voice)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "TTS switch failed"))
        return res

    @app.get("/api/llm/models")
    async def list_llm_models() -> dict[str, Any]:
        from dona.main import discover_local_llm_models

        models = await asyncio.to_thread(discover_local_llm_models, runtime.config)
        return {"models": models, "active": runtime.get_llm_inspection()["config"]}

    @app.post("/api/llm/switch")
    async def switch_llm(payload: LLMSwitchPayload) -> dict[str, Any]:
        res = await runtime.switch_llm(payload.backend, payload.model)
        if not res.get("ok"):
            raise HTTPException(status_code=400, detail=res.get("error", "LLM switch failed"))
        return res

    @app.get("/api/llm/inspect")
    async def inspect_llm() -> dict[str, Any]:
        return runtime.get_llm_inspection()

    @app.post("/api/llm/config")
    async def update_llm_config(payload: LLMConfigPayload) -> dict[str, Any]:
        cfg = runtime.update_llm_config(
            temperature=payload.temperature,
            max_tokens=payload.max_tokens,
            max_sentences=payload.max_sentences,
            extra_instructions=payload.extra_instructions,
        )
        return {"ok": True, "config": cfg}

    @app.post("/api/llm/clear")
    async def clear_llm_memory() -> dict[str, Any]:
        if runtime.llm is not None:
            runtime.llm.clear_history()
        hub.add_event("llm", "Cleared LLM conversation memory.")
        return {"ok": True}

    @app.post("/api/proactive/control")
    async def control_proactive(payload: ProactiveControlPayload) -> dict[str, Any]:
        if payload.muted is not None:
            runtime.state.proactive_muted = bool(payload.muted)
            hub.add_event(
                "proactive",
                f"Proactive alerts {'muted (silent mode)' if payload.muted else 'enabled'}.",
                level="warn" if payload.muted else "info",
            )
        if payload.action:
            act = payload.action.strip().lower()
            if act == "reset_cooldowns":
                runtime.state.reset_cooldowns()
                hub.add_event("proactive", "Reset all proactive cooldowns and escalations.")
            else:
                raise HTTPException(status_code=400, detail=f"Unknown proactive action: {act}")
        return {"ok": True, "timers": runtime.state.get_debug_timers()}

    @app.post("/api/robot/pose")
    async def set_robot_pose(payload: RobotPosePayload) -> dict[str, Any]:
        ok = await asyncio.to_thread(
            runtime.robot.set_pose,
            payload.pitch,
            payload.yaw,
            payload.roll,
            payload.left_ant,
            payload.right_ant,
            payload.duration,
        )
        return {"ok": bool(ok), "robot": runtime.robot.get_robot_status()}

    @app.post("/api/robot/power")
    async def control_robot_power(payload: RobotPowerPayload) -> dict[str, Any]:
        from dona.robot.controller import ReachyMiniRobot

        act = payload.action.strip().lower()
        mgr = getattr(runtime, "expressions", None)
        ft = getattr(runtime, "face_tracker", None)
        if act == "wake_up":
            ok = await asyncio.to_thread(runtime.robot.wake_up)
            if ok and ft is not None and runtime.config.face_tracking_enabled:
                ft.set_enabled(True)
            if (
                ok
                and mgr is not None
                and isinstance(runtime.robot, ReachyMiniRobot)
                and runtime.config.idle_motion_enabled
            ):
                mgr.start_idle()
            hub.add_event("robot", "Sent wake_up to Reachy Mini.")
        elif act == "sleep":
            if ft is not None:
                ft.set_enabled(False)
            if mgr is not None:
                mgr.stop_idle()
            ok = await asyncio.to_thread(runtime.robot.goto_sleep)
            hub.add_event("robot", "Sent goto_sleep to Reachy Mini.")
        else:
            raise HTTPException(status_code=400, detail=f"Unknown power action: {act}")
        return {"ok": bool(ok)}

    @app.get("/api/robot/camera.jpg")
    async def get_robot_camera_frame() -> Response:
        jpg = await asyncio.to_thread(runtime.robot.get_camera_jpeg)
        if not jpg:
            return Response(status_code=204)
        return Response(content=jpg, media_type="image/jpeg")

    @app.get("/api/export/sensors.csv")
    async def export_sensors_csv() -> Response:
        snap = _snapshot()
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["timestamp", "time", "temp_c", "humidity_pct", "pressure_hpa", "gas_ohm", "iaq", "present"])
        for row in snap["history"]:
            writer.writerow(
                [
                    row.get("ts"),
                    row.get("time"),
                    row.get("t"),
                    row.get("h"),
                    row.get("p"),
                    row.get("gas"),
                    row.get("iaq"),
                    int(bool(row.get("present"))),
                ]
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="dona-sensors.csv"'},
        )

    @app.get("/api/export/session.json")
    async def export_session_json() -> Response:
        snap = _snapshot()
        return Response(
            content=json.dumps(snap, indent=2, ensure_ascii=False),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="dona-session.json"'},
        )

    return app
