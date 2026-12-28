"""Unit tests for the Dona Web Admin Panel, TelemetryHub, and cross-platform factories."""

from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from starlette.testclient import TestClient

from dona.audio.fillers import FILLER_SCRIPTS
from dona.audio.stt import FasterWhisperSTT, MLXWhisperSTT, build_stt_engine
from dona.audio.tts import (
    ChatterboxMLXTTS,
    KokoroMLXTTS,
    KokoroOnnxTTS,
    MacOSSayTTS,
    WindowsSAPITTS,
    WoofTTS,
    _kokoro_lang_code,
    build_tts_engine,
    chatterbox_exaggeration_for_mood,
    chatterbox_temperature_for_mood,
)
from dona.audio.wakeword import WakeWordGate
from dona.brain.llm import MLXLocalLLM, OpenAICompatLLM, build_llm_backend
from dona.brain.persona import DONA_CORE_PROMPT
from dona.brain.state import DonaStateMachine
from dona.config import DonaConfig
from dona.main import DonaReachyApp, DonaRuntime, _pick_free_port
from dona.robot.controller import DesktopFallbackRobot, ReachyMiniRobot
from dona.sensors.scenarios import SIMULATION_NOTICE, ScenarioManager
from dona.sensors.serial_bridge import ArduinoSerialBridge, MockSensorBridge, detect_arduino_port
from dona.sensors.weather import WeatherFetcher, parse_ip_geo_payload
from dona.web.server import create_admin_app
from dona.web.telemetry import TelemetryHub


class TestWebAdminAndCrossPlatform(unittest.TestCase):
    def _make_runtime(self) -> tuple[DonaRuntime, TelemetryHub]:
        cfg = DonaConfig()
        sensors = MockSensorBridge(warmup_samples=2)
        sensors._emit_once()
        sensors._emit_once()
        robot = DesktopFallbackRobot()
        weather = WeatherFetcher(lat=cfg.weather_lat, lon=cfg.weather_lon, city="Istanbul")
        state = DonaStateMachine(config=cfg)
        hub = TelemetryHub()
        runtime = DonaRuntime(
            config=cfg,
            robot=robot,
            sensors=sensors,
            weather=weather,
            state=state,
            llm=None,
            tts=None,
            stt=None,
            fillers=None,
            hub=hub,
            ui_only=True,
        )
        return runtime, hub

    def test_telemetry_hub_records_history_and_snapshot(self) -> None:
        runtime, hub = self._make_runtime()
        r, iaq = runtime.sensors.get_latest()
        hub.record_sample(r, iaq)
        hub.add_chat("user", "Hello mom")
        hub.add_event("smoke", "Test alert", level="warn")
        hub.update_metrics(stt_ms=123.4, llm_ttft_ms=80.2, llm_tok_s=45.6, tts_ms=210.0, increment_turns=True)

        snap = hub.build_snapshot(runtime.sensors, runtime.state, None, runtime.config)
        self.assertTrue(snap["sensor"]["connected"])
        self.assertIn("iaq_score", snap["iaq"])
        self.assertEqual(len(snap["history"]), 1)
        self.assertEqual(snap["metrics"]["total_turns"], 1)
        self.assertEqual(snap["conversation"][0]["text"], "Hello mom")
        self.assertEqual(snap["events"][0]["kind"], "smoke")

    def test_admin_fastapi_endpoints(self) -> None:
        runtime, hub = self._make_runtime()
        app = create_admin_app(runtime, hub)
        client = TestClient(app)

        res_home = client.get("/")
        self.assertEqual(res_home.status_code, 200)
        self.assertIn("Dona", res_home.text)

        res_state = client.get("/api/state")
        self.assertEqual(res_state.status_code, 200)
        data = res_state.json()
        for key in ("sensor", "iaq", "brain", "thresholds", "metrics", "system"):
            self.assertIn(key, data)

        self.assertEqual(client.post("/api/hydration/reset").status_code, 200)

        res_sched = client.post("/api/schedule", json={"title": "Robotics Lab", "in_minutes": 5})
        self.assertEqual(res_sched.status_code, 200)
        self.assertEqual(len(runtime.state.schedule), 1)

        res_ack = client.post("/api/schedule/0/ack")
        self.assertEqual(res_ack.status_code, 200)
        self.assertTrue(runtime.state.schedule[0].acknowledged)

        res_thresh = client.post("/api/thresholds", json={"temp_high_c": 28.0, "iaq_warn_threshold": 40.0})
        self.assertEqual(res_thresh.status_code, 200)
        self.assertEqual(runtime.config.temp_high_c, 28.0)
        self.assertEqual(runtime.config.iaq_warn_threshold, 40.0)

        res_mock = client.post("/api/mock", json={"action": "smoke_on"})
        self.assertEqual(res_mock.status_code, 200)

        res_mood = client.post("/api/mood", json={"mood": "worried"})
        self.assertEqual(res_mood.status_code, 200)
        self.assertEqual(runtime.state.current_mood, "worried")

        res_chat = client.post("/api/chat", json={"text": "How is the room?"})
        self.assertEqual(res_chat.status_code, 200)
        self.assertTrue(res_chat.json()["ok"])
        self.assertIn("Mama is watching", res_chat.json()["reply"])

    def test_cross_platform_factories(self) -> None:
        self.assertIsInstance(build_stt_engine("mlx", "mlx-community/whisper-large-v3-turbo", "en"), MLXWhisperSTT)
        self.assertIsInstance(build_stt_engine("faster_whisper", "large-v3-turbo", "en"), FasterWhisperSTT)

        self.assertIsInstance(build_tts_engine("woof", "LoyalAI/Underdog-Woof", "juno"), WoofTTS)
        self.assertEqual(_kokoro_lang_code("bf_isabella"), "b")
        self.assertEqual(_kokoro_lang_code("af_heart"), "a")
        auto_tts = build_tts_engine("auto", "mlx-community/Kokoro-82M-bf16", "bf_isabella")
        self.assertIsInstance(auto_tts, (KokoroMLXTTS, KokoroOnnxTTS, WoofTTS))
        if isinstance(auto_tts, KokoroMLXTTS):
            self.assertEqual(auto_tts.voice, "bf_isabella")
        self.assertIsInstance(build_tts_engine("macos_say", "x", "af_heart"), MacOSSayTTS)
        self.assertIsInstance(build_tts_engine("windows_sapi", "x", "af_heart"), WindowsSAPITTS)
        self.assertIsInstance(
            build_tts_engine("kokoro_onnx", "x", "af_heart"),
            (KokoroOnnxTTS, WindowsSAPITTS, MacOSSayTTS),
        )
        self.assertIn("CANNOT turn on or adjust ventilation", DONA_CORE_PROMPT)
        self.assertIn("CANNOT count people", DONA_CORE_PROMPT)

        self.assertIsInstance(
            build_llm_backend("openai_compat", "mlx-m", "http://127.0.0.1:11434/v1", "k", "qwen3:8b", 100, 0.7),
            OpenAICompatLLM,
        )
        self.assertIsInstance(
            build_llm_backend("mlx", "mlx-community/Qwen3-4B-4bit", "http://127.0.0.1:11434/v1", "k", "qwen3:8b", 100, 0.7),
            MLXLocalLLM,
        )

        # Should not raise even when no Arduino is attached
        port = detect_arduino_port()
        self.assertTrue(port is None or isinstance(port, str))

    def test_reachy_mini_app_plugin_and_external_robot(self) -> None:
        self.assertEqual(DonaReachyApp.custom_app_url, "http://127.0.0.1:8765")
        self.assertTrue(DonaReachyApp.dont_start_webserver)

        calls: list[str] = []

        class FakeMedia:
            def start_recording(self) -> None:
                calls.append("start_recording")

            def start_playing(self) -> None:
                calls.append("start_playing")

            def stop_recording(self) -> None:
                calls.append("stop_recording")

            def stop_playing(self) -> None:
                calls.append("stop_playing")

            def get_input_audio_samplerate(self) -> int:
                return 16000

            def get_output_audio_samplerate(self) -> int:
                return 16000

        class FakeMini:
            media = FakeMedia()

            def __enter__(self):
                calls.append("enter")
                return self

            def __exit__(self, *args):
                calls.append("exit")

            def goto_target(self, **kwargs) -> None:
                calls.append("goto_target")

        robot = ReachyMiniRobot(external_mini=FakeMini())
        robot.connect()
        robot.close()

        self.assertIn("start_recording", calls)
        self.assertIn("start_playing", calls)
        self.assertIn("stop_recording", calls)
        self.assertIn("stop_playing", calls)
        self.assertNotIn("enter", calls)
        self.assertNotIn("exit", calls)

    def test_premade_scenarios_and_api_endpoints(self) -> None:
        runtime, hub = self._make_runtime()
        real_r, real_iaq = runtime.sensors.get_latest()

        mgr = ScenarioManager()
        mgr.start("room_colder", state=runtime.state, now_mono=100.0)
        sim_r, _ = mgr.get_effective(real_r, real_iaq, now_mono=112.0)
        assert sim_r is not None
        self.assertLess(sim_r.temperature_c, 14.0)

        mgr.start("room_hotter", state=runtime.state, now_mono=200.0)
        hot_r, _ = mgr.get_effective(real_r, real_iaq, now_mono=212.0)
        assert hot_r is not None
        self.assertGreater(hot_r.temperature_c, 40.0)

        mgr.start("smoking_curiosity", state=runtime.state, now_mono=300.0)
        smoke_r, smoke_iaq = mgr.get_effective(real_r, real_iaq, now_mono=308.0)
        assert smoke_r is not None and smoke_iaq is not None
        self.assertTrue(smoke_iaq.smoke_alert)

        mgr.stop(state=runtime.state)
        restored_r, _ = mgr.get_effective(real_r, real_iaq, now_mono=320.0)
        self.assertIs(restored_r, real_r)

        app = create_admin_app(runtime, hub)
        client = TestClient(app)

        res_start = client.post("/api/scenario/start", json={"scenario_id": "smoking_curiosity"})
        self.assertEqual(res_start.status_code, 200)
        sim_info = res_start.json()["simulation"]
        self.assertTrue(sim_info["active"])
        self.assertEqual(sim_info["notice"], SIMULATION_NOTICE)

        res_state = client.get("/api/state")
        self.assertEqual(res_state.status_code, 200)
        self.assertTrue(res_state.json()["simulation"]["active"])
        self.assertIn("SIMULATION", res_state.json()["simulation"]["notice"])

        res_stop = client.post("/api/scenario/stop")
        self.assertEqual(res_stop.status_code, 200)
        self.assertFalse(res_stop.json()["simulation"]["active"])

    def test_ip_geo_payload_parsers(self) -> None:
        # geojs.io / ipapi.co style (latitude/longitude as strings or floats)
        self.assertEqual(
            parse_ip_geo_payload({"latitude": "41.0082", "longitude": "28.9784", "city": "Istanbul"}),
            (41.0082, 28.9784, "Istanbul"),
        )
        # ipwho.is style
        self.assertEqual(
            parse_ip_geo_payload({"success": True, "latitude": 38.7223, "longitude": -9.1393, "city": "Lisbon"}),
            (38.7223, -9.1393, "Lisbon"),
        )
        # failed lookup or empty dict
        self.assertIsNone(parse_ip_geo_payload({"success": False, "message": "reserved range"}))
        self.assertIsNone(parse_ip_geo_payload({"error": True}))
        self.assertIsNone(parse_ip_geo_payload({}))

    def test_wake_word_gate_and_api(self) -> None:
        # Strict mode by default (conversation_window_sec == 0.0)
        strict_gate = WakeWordGate()
        self.assertEqual(strict_gate.conversation_window_sec, 0.0)

        # Rejects background chatter when sleeping
        d0 = strict_gate.check("Let's grab coffee later", now_mono=100.0)
        self.assertFalse(d0.accepted)
        self.assertEqual(d0.reason, "no_wake_word")

        # Accepts leading wake word + strips prefix cleanly
        d1 = strict_gate.check("Hey Dona, what's the weather?", now_mono=101.0)
        self.assertTrue(d1.accepted)
        self.assertFalse(d1.wake_only)
        self.assertEqual(d1.cleaned_text, "what's the weather?")

        # mark_active() in strict mode keeps Dona asleep so she won't answer everything
        strict_gate.mark_active(now_mono=101.5)
        self.assertFalse(strict_gate.is_awake(now_mono=102.0))
        self.assertFalse(strict_gate.check("Let's grab coffee later", now_mono=102.0).accepted)

        # Accepts wake-only phrasing (including Whisper 'Donna' variant) and wakes for 1 request
        d2 = strict_gate.check("Hey Donna!", now_mono=102.5)
        self.assertTrue(d2.accepted)
        self.assertTrue(d2.wake_only)
        self.assertEqual(d2.cleaned_text, "")
        strict_gate.mark_wake_only(now_mono=102.5)
        self.assertTrue(strict_gate.is_awake(now_mono=105.0))
        d2_followup = strict_gate.check("What is the room temperature?", now_mono=105.0)
        self.assertTrue(d2_followup.accepted)
        self.assertEqual(d2_followup.reason, "followup_window")
        strict_gate.sleep()
        self.assertFalse(strict_gate.is_awake(now_mono=106.0))

        # Accepts trailing canonical vocative while keeping full question
        d3 = strict_gate.check("Is it cold outside, Dona?", now_mono=103.0)
        self.assertTrue(d3.accepted)
        self.assertFalse(d3.wake_only)
        self.assertEqual(d3.cleaned_text, "Is it cold outside, Dona?")

        # Accepts leading phonetic STT mishearings (bona/bola/dola)
        d_bona = strict_gate.check("Bona, what time is it?", now_mono=103.5)
        self.assertTrue(d_bona.accepted)
        self.assertFalse(d_bona.wake_only)
        self.assertEqual(d_bona.cleaned_text, "what time is it?")

        d_bola = strict_gate.check("Hey Bola, is it raining?", now_mono=104.0)
        self.assertTrue(d_bola.accepted)
        self.assertEqual(d_bola.cleaned_text, "is it raining?")

        d_dola = strict_gate.check("Dola", now_mono=104.2)
        self.assertTrue(d_dola.accepted)
        self.assertTrue(d_dola.wake_only)

        # Accepts real-world Whisper mishearings and flexible greeting/trailing punctuation
        for phrase, expected_clean, expected_wake_only in (
            ("Lona, what's the weather right now?", "what's the weather right now?", False),
            ("Hey. Dona, what time is it?", "what time is it?", False),
            ("Oh, Dona!", "", True),
            ("...Dona", "", True),
            ("What's the weather Dona?", "What's the weather Dona?", False),
            ("Donor, set a timer", "set a timer", False),
        ):
            res = strict_gate.check(phrase, now_mono=104.3)
            self.assertTrue(res.accepted, f"Expected wake phrase to be accepted: {phrase}")
            self.assertEqual(res.wake_only, expected_wake_only, f"Unexpected wake_only for: {phrase}")
            self.assertEqual(res.cleaned_text, expected_clean, f"Unexpected cleaned_text for: {phrase}")

        # Rejects mid-sentence wake words, phonetic lookalikes, and trailing non-canonical aliases
        for ignored in (
            "I saw Lona yesterday",
            "I ate a dona kebab today",
            "Tell Donna I will call later",
            "That was a bona fide deal",
            "Pass the bola please",
            "Look at that, bola",
        ):
            res = strict_gate.check(ignored, now_mono=104.5)
            self.assertFalse(res.accepted, f"Expected mid/false wake phrase to be rejected: {ignored}")
            self.assertEqual(res.reason, "no_wake_word")

        # Optional follow-up window mode works when explicitly configured
        window_gate = WakeWordGate(conversation_window_sec=15.0)
        window_gate.mark_active(now_mono=110.0)
        d4 = window_gate.check("Should I wear a jacket?", now_mono=118.0)
        self.assertTrue(d4.accepted)
        self.assertEqual(d4.reason, "followup_window")

        d5 = window_gate.check("Should I wear a jacket?", now_mono=130.0)
        self.assertFalse(d5.accepted)

        # Error fillers should not ask about drinking water
        for _, text in FILLER_SCRIPTS["error"]:
            self.assertNotIn("water", text.lower())

        # Admin API wake endpoints
        runtime, hub = self._make_runtime()
        app = create_admin_app(runtime, hub)
        client = TestClient(app)

        st = client.get("/api/state").json()
        self.assertIn("wake", st)
        self.assertTrue(st["wake"]["enabled"])
        self.assertFalse(st["brain"]["hydration_enabled"])

        res_wake = client.post("/api/wake", json={"action": "wake"})
        self.assertEqual(res_wake.status_code, 200)
        self.assertTrue(res_wake.json()["wake"]["awake"])

        res_off = client.post("/api/wake", json={"enabled": False})
        self.assertEqual(res_off.status_code, 200)
        self.assertFalse(res_off.json()["wake"]["enabled"])

    def test_detect_arduino_port_ignores_macos_virtual_ports(self) -> None:
        class FakePort:
            def __init__(self, device: str, description: str = "n/a", manufacturer=None, vid=None, pid=None) -> None:
                self.device = device
                self.description = description
                self.manufacturer = manufacturer
                self.vid = vid
                self.pid = pid

        virtual_only = [
            FakePort("/dev/cu.debug-console"),
            FakePort("/dev/cu.Bluetooth-Incoming-Port"),
            FakePort("/dev/cu.usbmodem5B900432101", description="USB Single Serial", vid=0x1A86, pid=0x55D3),
        ]
        with patch("serial.tools.list_ports.comports", return_value=virtual_only):
            with patch("glob.glob", return_value=[]):
                self.assertIsNone(detect_arduino_port())

        with_nano = virtual_only + [
            FakePort("/dev/cu.usbserial-A106PYXV", description="FT232R USB UART", manufacturer="FTDI", vid=0x0403, pid=0x6001),
        ]
        with patch("serial.tools.list_ports.comports", return_value=with_nano):
            self.assertEqual(detect_arduino_port(), "/dev/cu.usbserial-A106PYXV")

    def test_pick_free_port_skips_occupied_port(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
            occupied.bind(("127.0.0.1", 0))
            busy_port = occupied.getsockname()[1]
            occupied.listen(1)
            chosen = _pick_free_port("127.0.0.1", busy_port, attempts=5)
            self.assertIsNotNone(chosen)
            assert chosen is not None
            self.assertGreater(chosen, busy_port)

    def test_serial_control_and_http_sensor_ingest(self) -> None:
        runtime, hub = self._make_runtime()
        app = create_admin_app(runtime, hub)
        client = TestClient(app)

        res_ing = client.post(
            "/api/sensor/ingest",
            json={"t": 24.5, "h": 48.0, "p": 1012.0, "gas": 180000.0, "present": 1},
        )
        self.assertEqual(res_ing.status_code, 200)
        self.assertTrue(res_ing.json()["ok"])

        res_latest = client.get("/api/sensor/latest")
        self.assertEqual(res_latest.status_code, 200)
        latest = res_latest.json()
        self.assertTrue(latest["sensor"]["connected"])
        self.assertEqual(latest["sensor"]["temperature_c"], 24.5)
        self.assertGreaterEqual(len(latest["serial"]["raw_lines"]), 1)

        res_pause = client.post("/api/serial/control", json={"action": "pause"})
        self.assertEqual(res_pause.status_code, 200)
        self.assertTrue(res_pause.json()["serial"]["paused"])

        res_resume = client.post("/api/serial/control", json={"action": "resume"})
        self.assertEqual(res_resume.status_code, 200)
        self.assertFalse(res_resume.json()["serial"]["paused"])

        bridge = ArduinoSerialBridge(port="auto")
        bridge.pause()
        self.assertTrue(bridge.is_paused())
        bridge.resume()
        self.assertFalse(bridge.is_paused())
        bridge.set_port("COM6")
        self.assertEqual(bridge.requested_port, "COM6")

        bridge._parse_json_line('{"error":"bme680_not_found","i2c":[],"present":1,"uptime_ms":1000}')
        self.assertTrue(bridge.get_latest_present())
        self.assertIn("I2C bus empty", bridge.get_last_error() or "")

        bridge._parse_json_line('{"error":"bme680_not_found","i2c":["0x76"],"chip_id":"0x60","present":0,"uptime_ms":2000}')
        self.assertFalse(bridge.get_latest_present())
        self.assertIn("BME280", bridge.get_last_error() or "")

    def test_mission_control_admin_endpoints(self) -> None:
        runtime, hub = self._make_runtime()
        r, iaq = runtime.sensors.get_latest()
        hub.record_sample(r, iaq)
        app = create_admin_app(runtime, hub)
        client = TestClient(app)

        # Snapshot includes Mission Control fields
        snap = client.get("/api/state").json()
        for key in ("audio", "robot", "llm"):
            self.assertIn(key, snap)
        self.assertIn("timers", snap["brain"])

        # Mic mute & Puppet speak
        res_mute = client.post("/api/audio/mute", json={"muted": True})
        self.assertEqual(res_mute.status_code, 200)
        self.assertTrue(res_mute.json()["user_muted"])
        client.post("/api/audio/mute", json={"muted": False})

        res_puppet = client.post("/api/puppet/speak", json={"text": "Put on a sweater, darling.", "mood": "worried"})
        self.assertEqual(res_puppet.status_code, 200)
        self.assertEqual(res_puppet.json()["mood"], "worried")

        # LLM Inspector + config + clear
        res_insp = client.get("/api/llm/inspect")
        self.assertEqual(res_insp.status_code, 200)
        self.assertIn("LIVE HOME CONTEXT", res_insp.json()["system_prompt"])

        res_lcfg = client.post(
            "/api/llm/config",
            json={"temperature": 0.4, "max_tokens": 75, "max_sentences": 1, "extra_instructions": "Be brief."},
        )
        self.assertEqual(res_lcfg.status_code, 200)
        self.assertEqual(runtime.config.llm_max_sentences, 1)
        self.assertIn("Be brief.", client.get("/api/llm/inspect").json()["system_prompt"])
        self.assertEqual(client.post("/api/llm/clear").status_code, 200)

        # Proactive mute + reset_cooldowns + extended thresholds
        res_pm = client.post("/api/proactive/control", json={"muted": True})
        self.assertEqual(res_pm.status_code, 200)
        self.assertTrue(res_pm.json()["timers"]["proactive_muted"])
        res_pr = client.post("/api/proactive/control", json={"muted": False, "action": "reset_cooldowns"})
        self.assertEqual(res_pr.status_code, 200)
        self.assertFalse(res_pr.json()["timers"]["proactive_muted"])

        res_th = client.post(
            "/api/thresholds",
            json={"humidity_low": 25.0, "humidity_high": 75.0, "alert_persist_sec": 45.0, "global_alert_cooldown_sec": 180.0},
        )
        self.assertEqual(res_th.status_code, 200)
        self.assertEqual(runtime.config.alert_persist_sec, 45.0)
        self.assertEqual(runtime.config.global_alert_cooldown_sec, 180.0)

        # Robot pose, power, camera & serial ports list
        res_pose = client.post("/api/robot/pose", json={"pitch": 5.0, "yaw": -10.0, "roll": 2.0, "left_ant": 15.0, "right_ant": 15.0})
        self.assertEqual(res_pose.status_code, 200)
        self.assertTrue(res_pose.json()["ok"])
        self.assertEqual(res_pose.json()["robot"]["pose"]["yaw"], -10.0)
        self.assertEqual(client.post("/api/robot/power", json={"action": "wake_up"}).status_code, 200)
        self.assertEqual(client.get("/api/robot/camera.jpg").status_code, 204)
        self.assertEqual(client.get("/api/serial/ports").status_code, 200)

        # Exports (CSV & JSON)
        res_csv = client.get("/api/export/sensors.csv")
        self.assertEqual(res_csv.status_code, 200)
        self.assertIn("timestamp,time,temp_c,humidity_pct", res_csv.text)
        res_json = client.get("/api/export/session.json")
        self.assertEqual(res_json.status_code, 200)
        self.assertIn("sensor", res_json.json())

        # Model discovery + live TTS/LLM switches + no robot movement UI controls
        res_models = client.get("/api/llm/models")
        self.assertEqual(res_models.status_code, 200)
        self.assertGreaterEqual(len(res_models.json()["models"]), 2)

        res_llm_sw = client.post(
            "/api/llm/switch",
            json={"backend": "mlx", "model": "mlx-community/Qwen2.5-3B-Instruct-4bit"},
        )
        self.assertEqual(res_llm_sw.status_code, 200)
        self.assertEqual(runtime.config.llm_model, "mlx-community/Qwen2.5-3B-Instruct-4bit")

        res_tts_sw1 = client.post("/api/tts/switch", json={"backend": "woof", "voice": "juno"})
        self.assertEqual(res_tts_sw1.status_code, 200)
        self.assertEqual(runtime.config.tts_backend, "woof")
        self.assertEqual(runtime.config.tts_voice, "juno")

        res_tts_sw2 = client.post("/api/tts/switch", json={"backend": "kokoro", "voice": "bf_isabella"})
        self.assertEqual(res_tts_sw2.status_code, 200)
        self.assertEqual(runtime.config.tts_backend, "kokoro")
        self.assertEqual(runtime.config.tts_voice, "bf_isabella")

        html = client.get("/").text
        self.assertNotIn("pose-pitch", html)
        self.assertNotIn("Wake Up Motors", html)
        self.assertIn("Diagnostics &amp; Export", html)

    def test_mlx_worker_single_thread_and_streaming(self) -> None:
        from concurrent.futures import ThreadPoolExecutor
        import threading

        from dona.mlx_worker import is_mlx_thread, run_in_mlx_thread, stream_in_mlx_thread

        self.assertFalse(is_mlx_thread())

        def _check_worker() -> tuple[int, bool]:
            # Re-entrant run_in_mlx_thread must also succeed without deadlock
            nested = run_in_mlx_thread(lambda: (threading.get_ident(), is_mlx_thread()))
            return nested

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: run_in_mlx_thread(_check_worker), range(8)))

        worker_ids = {tid for tid, inside in results}
        self.assertEqual(len(worker_ids), 1)
        self.assertTrue(all(inside for _, inside in results))
        self.assertNotIn(threading.get_ident(), worker_ids)
        worker_id = next(iter(worker_ids))

        # Stream across caller threads & test early break cleanup + re-entrancy
        closed = False

        def _gen(n: int):
            nonlocal closed
            try:
                for i in range(n):
                    self.assertEqual(threading.get_ident(), worker_id)
                    yield i
            finally:
                closed = True

        collected: list[int] = []
        with ThreadPoolExecutor(max_workers=2) as pool:
            def _consume_partial() -> list[int]:
                out = []
                for x in stream_in_mlx_thread(_gen, 10):
                    out.append(x)
                    if x == 2:
                        break
                return out

            collected = pool.submit(_consume_partial).result()

        self.assertEqual(collected, [0, 1, 2])
        self.assertTrue(closed)

        # Re-entrant stream inside run_in_mlx_thread
        reentrant_items = run_in_mlx_thread(lambda: list(stream_in_mlx_thread(_gen, 3)))
        self.assertEqual(reentrant_items, [0, 1, 2])

        # Exception propagation
        def _boom_fn() -> None:
            raise ValueError("worker-boom")

        with self.assertRaises(ValueError):
            run_in_mlx_thread(_boom_fn)

        def _boom_gen():
            yield "ok"
            raise RuntimeError("stream-boom")

        it = stream_in_mlx_thread(_boom_gen)
        self.assertEqual(next(it), "ok")
        with self.assertRaises(RuntimeError):
            next(it)

    def test_mlx_cross_thread_gpu_stream_eval(self) -> None:
        from concurrent.futures import ThreadPoolExecutor

        from dona.mlx_worker import run_in_mlx_thread

        def _try_make_array():
            try:
                import mlx.core as mx
            except ImportError:
                return None
            return mx.zeros((4, 4)) + 1.0

        with ThreadPoolExecutor(max_workers=2) as pool:
            arr = pool.submit(run_in_mlx_thread, _try_make_array).result()
            if arr is None:
                self.skipTest("mlx not available on this platform")

            def _eval_array(x):
                import mlx.core as mx

                mx.eval(x)
                return float(x[0, 0].item())

            val = pool.submit(run_in_mlx_thread, _eval_array, arr).result()

        self.assertEqual(val, 1.0)

    def test_physical_reachy_always_uses_reachy_mic_never_host_fallback(self) -> None:
        from types import SimpleNamespace
        import numpy as np

        class _SilentThenSpeechMedia:
            def __init__(self, emit_speech_after_connect: bool = True) -> None:
                self._emit_speech_after_connect = emit_speech_after_connect
                self.connected_samples_read = 0

            def start_recording(self) -> None:
                pass

            def start_playing(self) -> None:
                pass

            def stop_recording(self) -> None:
                pass

            def stop_playing(self) -> None:
                pass

            def get_input_audio_samplerate(self) -> int:
                return 16000

            def get_output_audio_samplerate(self) -> int:
                return 16000

            def get_audio_sample(self) -> np.ndarray:
                self.connected_samples_read += 1
                # Return digital silence during initial 15-frame connect probe
                if self.connected_samples_read <= 15 or not self._emit_speech_after_connect:
                    return np.zeros(512, dtype=np.float32)
                return np.full(512, 0.25, dtype=np.float32)

        class _ClientWithStatus:
            def __init__(self, simulation_enabled: bool = False, raises: bool = False) -> None:
                self._simulation_enabled = simulation_enabled
                self._raises = raises

            def get_status(self):
                if self._raises:
                    raise RuntimeError("daemon status unavailable")
                return SimpleNamespace(simulation_enabled=self._simulation_enabled, mockup_sim_enabled=False)

        class _FakeMini:
            def __init__(self, client=None, emit_speech_after_connect: bool = True) -> None:
                self.media = _SilentThenSpeechMedia(emit_speech_after_connect=emit_speech_after_connect)
                if client is not None:
                    self.client = client

            def goto_target(self, **kwargs) -> None:
                pass

        with (
            patch("dona.robot.controller.sys.platform", "darwin"),
            patch("dona.robot.controller.time.sleep", return_value=None),
            patch.object(ReachyMiniRobot, "_start_host_mic_fallback", return_value=True) as mock_fallback,
        ):
            # 1. Physical Reachy Mini (simulation_enabled=False): must NEVER use host mic fallback
            physical_robot = ReachyMiniRobot(external_mini=_FakeMini(client=_ClientWithStatus(simulation_enabled=False)))
            physical_robot.connect()
            try:
                mock_fallback.assert_not_called()
                self.assertEqual(physical_robot.get_audio_source_name(), "Reachy Mini Audio")
                status = physical_robot.get_robot_status()
                self.assertFalse(status["fallback_active"])
                self.assertFalse(status["simulation_mode"])
                chunk = physical_robot.read_mic_16k()
                self.assertIsNotNone(chunk)
                assert chunk is not None
                self.assertAlmostEqual(float(np.max(np.abs(chunk))), 0.25, places=5)
            finally:
                physical_robot.close()

            # 2. Unknown daemon status (missing client or get_status raises): safely treated as physical
            mock_fallback.reset_mock()
            missing_client_robot = ReachyMiniRobot(external_mini=_FakeMini(client=None))
            missing_client_robot.connect()
            missing_client_robot.close()
            mock_fallback.assert_not_called()
            self.assertEqual(missing_client_robot.get_audio_source_name(), "Reachy Mini Audio")
            self.assertFalse(missing_client_robot.get_robot_status()["simulation_mode"])

            mock_fallback.reset_mock()
            failing_status_robot = ReachyMiniRobot(external_mini=_FakeMini(client=_ClientWithStatus(raises=True)))
            failing_status_robot.connect()
            failing_status_robot.close()
            mock_fallback.assert_not_called()
            self.assertEqual(failing_status_robot.get_audio_source_name(), "Reachy Mini Audio")
            self.assertFalse(failing_status_robot.get_robot_status()["simulation_mode"])

            # 3. Simulated Reachy Mini (simulation_enabled=True) with silent mic: fallback allowed
            mock_fallback.reset_mock()
            sim_robot = ReachyMiniRobot(
                external_mini=_FakeMini(
                    client=_ClientWithStatus(simulation_enabled=True),
                    emit_speech_after_connect=False,
                )
            )
            sim_robot.connect()
            try:
                mock_fallback.assert_called_once()
                self.assertTrue(sim_robot.get_robot_status()["simulation_mode"])
            finally:
                sim_robot.close()

    def test_arduino_bridge_temp_calibration_and_admin_threshold_update(self) -> None:
        bridge = ArduinoSerialBridge(port="auto", temp_offset_c=-4.0)
        # Steady-state uptime (60 min = 3600000 ms): full -4.0 C offset + RH compensation
        bridge._parse_json_line(
            '{"t":28.00,"h":34.00,"p":1012.00,"gas":185000,"present":1,"uptime_ms":3600000}'
        )
        reading, _ = bridge.get_latest()
        assert reading is not None
        self.assertEqual(reading.temperature_c, 24.0)
        self.assertGreater(reading.humidity_pct, 40.0)
        self.assertEqual(bridge.get_calibration_info()["raw_temperature_c"], 28.0)
        self.assertEqual(bridge.iaq_processor._baseline_samples, 1)

        # Updating offset live re-computes latest reading without double-counting IAQ samples
        bridge.set_temp_offset(-2.0)
        updated, _ = bridge.get_latest()
        assert updated is not None
        self.assertEqual(updated.temperature_c, 26.0)
        self.assertEqual(bridge.iaq_processor._baseline_samples, 1)

        # Cold-start packet (uptime_ms=0) applies 0.0 cooling offset
        cold_bridge = ArduinoSerialBridge(port="auto", temp_offset_c=-4.0)
        cold_bridge._parse_json_line(
            '{"t":28.00,"h":34.00,"p":1012.00,"gas":185000,"present":1,"uptime_ms":0}'
        )
        cold_reading, _ = cold_bridge.get_latest()
        assert cold_reading is not None
        self.assertEqual(cold_reading.temperature_c, 28.0)
        self.assertEqual(cold_bridge.get_calibration_info()["applied_offset_c"], 0.0)

        # Admin Panel POST /api/thresholds updates both runtime.config and runtime.sensors
        runtime, hub = self._make_runtime()
        app = create_admin_app(runtime, hub)
        client = TestClient(app)

        res = client.post("/api/thresholds", json={"temp_offset_c": -2.5})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(runtime.config.temp_offset_c, -2.5)
        self.assertEqual(runtime.sensors.get_temp_offset(), -2.5)

        state_data = client.get("/api/state").json()
        self.assertEqual(state_data["thresholds"]["temp_offset_c"], -2.5)
        self.assertEqual(state_data["sensor"]["temp_offset_c"], -2.5)

    def test_rtx2050_low_latency_config_and_bat(self) -> None:
        import os
        from unittest.mock import patch

        stt = build_stt_engine("faster_whisper", "base.en", "en", device="cpu", compute_type="int8")
        self.assertIsInstance(stt, FasterWhisperSTT)
        self.assertEqual(stt.device, "cpu")
        self.assertEqual(stt.compute_type, "int8")
        self.assertEqual(stt.model_size, "base.en")

        with patch.dict(os.environ, {"STT_DEVICE": "cpu", "STT_COMPUTE_TYPE": "int8"}, clear=False):
            cfg = DonaConfig.from_env()
            self.assertEqual(cfg.stt_device, "cpu")
            self.assertEqual(cfg.stt_compute_type, "int8")

        bat_path = Path(__file__).resolve().parent.parent / "Start-Dona-RTX2050.bat"
        self.assertTrue(bat_path.exists())
        bat_text = bat_path.read_text(encoding="utf-8")
        self.assertIn("qwen2.5:1.5b", bat_text)
        self.assertIn("STT_MODEL=base.en", bat_text)
        self.assertIn("STT_DEVICE=cpu", bat_text)
        self.assertIn("STT_COMPUTE_TYPE=int8", bat_text)

    def test_apply_rtx2050_profile_preserves_custom_keys_and_creates_backup(self) -> None:
        import os
        import tempfile
        from unittest.mock import patch

        from dona.apply_rtx2050_profile import apply_rtx2050_profile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_path = root / ".env"
            original = "SERIAL_PORT=COM7\nTEMP_OFFSET_C=-2.5\nOPENAI_MODEL=qwen3:8b\nICS_FOLDER=C:/cal\n"
            env_path.write_text(original, encoding="utf-8")

            apply_rtx2050_profile(env_path=env_path, project_root=root)

            backup = root / ".env.bak"
            self.assertTrue(backup.exists())
            self.assertEqual(backup.read_text(encoding="utf-8"), original)

            updated_text = env_path.read_text(encoding="utf-8")
            self.assertIn("SERIAL_PORT=COM7", updated_text)
            self.assertIn("TEMP_OFFSET_C=-2.5", updated_text)
            self.assertIn("ICS_FOLDER=C:/cal", updated_text)
            self.assertIn("OPENAI_MODEL=qwen2.5:1.5b", updated_text)
            self.assertIn("STT_MODEL=base.en", updated_text)
            self.assertIn("STT_DEVICE=cpu", updated_text)
            self.assertIn("STT_COMPUTE_TYPE=int8", updated_text)
            self.assertIn("FACE_TRACKING_ENABLED=false", updated_text)

            with patch.dict(os.environ, {}, clear=True):
                cfg = DonaConfig.from_env(env_path)
                self.assertEqual(cfg.serial_port, "COM7")
                self.assertEqual(cfg.temp_offset_c, -2.5)
                self.assertEqual(cfg.llm_backend, "openai_compat")
                self.assertEqual(cfg.openai_model, "qwen2.5:1.5b")
                self.assertEqual(cfg.stt_model, "base.en")
                self.assertEqual(cfg.stt_device, "cpu")
                self.assertEqual(cfg.stt_compute_type, "int8")
                self.assertFalse(cfg.face_tracking_enabled)

        setup_bat = Path(__file__).resolve().parent.parent / "Setup-RTX2050-ReachyApp.bat"
        self.assertTrue(setup_bat.exists())
        setup_text = setup_bat.read_text(encoding="utf-8")
        self.assertIn("dona.apply_rtx2050_profile", setup_text)
        self.assertIn("dona.register_reachy_app", setup_text)

    def test_chatterbox_mlx_tts_engine_and_routing(self) -> None:
        import tempfile
        from types import SimpleNamespace
        import numpy as np

        from dona.main import discover_local_llm_models
        from dona.mlx_worker import is_mlx_thread

        # 1. Config defaults point to Chatterbox Turbo 4-bit
        cfg = DonaConfig()
        self.assertEqual(cfg.tts_backend, "chatterbox")
        self.assertEqual(cfg.tts_model, "mlx-community/chatterbox-turbo-4bit")
        self.assertEqual(cfg.tts_voice, "turbo-4bit")
        self.assertEqual(cfg.tts_ref_audio, "")

        # 2. Factory routing on Apple Silicon vs missing mlx_audio / Windows
        with (
            patch("dona.audio.tts.sys.platform", "darwin"),
            patch("platform.machine", return_value="arm64"),
            patch("dona.audio.tts.importlib.util.find_spec", return_value=object()),
        ):
            cb = build_tts_engine("chatterbox", "", "turbo-4bit")
            self.assertIsInstance(cb, ChatterboxMLXTTS)
            self.assertEqual(cb.model_repo, "mlx-community/chatterbox-turbo-4bit")

            cb_auto = build_tts_engine("auto", "", "turbo-4bit")
            self.assertIsInstance(cb_auto, ChatterboxMLXTTS)

            cb_std = build_tts_engine("chatterbox", "", "standard-4bit")
            self.assertIsInstance(cb_std, ChatterboxMLXTTS)
            self.assertEqual(cb_std.model_repo, "mlx-community/chatterbox-4bit")

        with (
            patch("dona.audio.tts.sys.platform", "darwin"),
            patch("platform.machine", return_value="arm64"),
            patch("dona.audio.tts.importlib.util.find_spec", return_value=None),
        ):
            fb = build_tts_engine("chatterbox", "", "turbo-4bit")
            self.assertIsInstance(fb, (KokoroOnnxTTS, WoofTTS))

        with patch("dona.audio.tts.sys.platform", "win32"):
            fb_win = build_tts_engine("chatterbox", "", "turbo-4bit")
            self.assertIsInstance(fb_win, (KokoroOnnxTTS, WoofTTS))

        # 3. Synthesize behavior: MLX thread, Turbo vs standard kwargs, ref_audio prepared once
        class _FakeChatterboxTurboModel:
            sample_rate = 24000

            def __init__(self) -> None:
                self.prep_calls: list[str] = []
                self.gen_calls: list[tuple[str, dict, bool]] = []

            def prepare_conditionals(self, path: str) -> None:
                self.prep_calls.append(path)

            def generate(self, text: str, **kwargs):
                self.gen_calls.append((text, dict(kwargs), is_mlx_thread()))
                yield SimpleNamespace(audio=np.full(120, 0.2, dtype=np.float32), sample_rate=24000)

        class _FakeChatterboxStandardModel(_FakeChatterboxTurboModel):
            pass

        with tempfile.NamedTemporaryFile(suffix=".wav") as tmp_ref:
            fake_turbo = _FakeChatterboxTurboModel()
            turbo_tts = ChatterboxMLXTTS(
                model_repo="mlx-community/chatterbox-turbo-4bit",
                voice="turbo-4bit",
                ref_audio=tmp_ref.name,
            )
            turbo_tts._model = fake_turbo
            a1, sr1 = turbo_tts.synthesize("Hello honey.", mood="calm")
            a2, sr2 = turbo_tts.synthesize("Are you smoking?", mood="scolding")
            self.assertEqual(sr1, 24000)
            self.assertEqual(sr2, 24000)
            self.assertEqual(a1.dtype, np.float32)
            self.assertEqual(len(a1), 120)
            self.assertEqual(len(a2), 120)
            self.assertEqual(fake_turbo.prep_calls, [tmp_ref.name])
            self.assertTrue(all(on_mlx for _, _, on_mlx in fake_turbo.gen_calls))
            kw_calm = fake_turbo.gen_calls[0][1]
            kw_scold = fake_turbo.gen_calls[1][1]
            self.assertEqual(kw_calm["temperature"], chatterbox_temperature_for_mood("calm"))
            self.assertEqual(kw_scold["temperature"], chatterbox_temperature_for_mood("scolding"))
            self.assertNotIn("exaggeration", kw_calm)
            self.assertNotIn("cfg_weight", kw_calm)

            # Low patience raises Turbo temperature directly
            self.assertGreater(
                chatterbox_temperature_for_mood("calm", patience=10),
                chatterbox_temperature_for_mood("calm", patience=100),
            )
            turbo_tts.synthesize("Listen to me.", mood="calm", patience=15)
            kw_low_pat = fake_turbo.gen_calls[2][1]
            self.assertEqual(kw_low_pat["temperature"], chatterbox_temperature_for_mood("calm", patience=15))
            self.assertNotIn("exaggeration", kw_low_pat)

        fake_std = _FakeChatterboxStandardModel()
        std_tts = ChatterboxMLXTTS(model_repo="mlx-community/chatterbox-4bit", voice="standard-4bit")
        std_tts._model = fake_std
        std_audio, std_sr = std_tts.synthesize("Put on a sweater!", mood="worried")
        self.assertEqual(std_sr, 24000)
        self.assertEqual(len(std_audio), 120)
        std_kw = fake_std.gen_calls[0][1]
        self.assertTrue(fake_std.gen_calls[0][2])
        self.assertEqual(std_kw["exaggeration"], chatterbox_exaggeration_for_mood("worried"))
        self.assertEqual(std_kw["cfg_weight"], 0.5)
        self.assertEqual(std_kw["lang_code"], "en")

        # Low patience raises Standard exaggeration and temperature directly
        self.assertGreater(
            chatterbox_exaggeration_for_mood("worried", patience=10),
            chatterbox_exaggeration_for_mood("worried", patience=100),
        )
        std_tts.synthesize("Put on a sweater right now!", mood="calm", patience=15)
        std_kw_low = fake_std.gen_calls[1][1]
        self.assertEqual(std_kw_low["exaggeration"], chatterbox_exaggeration_for_mood("calm", patience=15))
        self.assertEqual(std_kw_low["temperature"], chatterbox_temperature_for_mood("calm", patience=15))

        # 4. discover_local_llm_models excludes chatterbox and S3TokenizerV2
        with tempfile.TemporaryDirectory() as tmp_home:
            hub = Path(tmp_home) / ".cache" / "huggingface" / "hub"
            for name in (
                "models--mlx-community--chatterbox-turbo-4bit",
                "models--mlx-community--S3TokenizerV2",
                "models--mlx-community--Qwen2.5-3B-Instruct-4bit",
            ):
                (hub / name / "snapshots" / "abc").mkdir(parents=True)
            with patch("pathlib.Path.home", return_value=Path(tmp_home)):
                discovered = discover_local_llm_models(cfg)
            model_ids = [m["model"] for m in discovered]
            self.assertNotIn("mlx-community/chatterbox-turbo-4bit", model_ids)
            self.assertNotIn("mlx-community/S3TokenizerV2", model_ids)
            self.assertIn("mlx-community/Qwen2.5-3B-Instruct-4bit", model_ids)

        # 5. Admin API /api/tts/switch supports Chatterbox Turbo 4-bit & FP16 presets
        runtime, hub = self._make_runtime()
        app = create_admin_app(runtime, hub)
        client = TestClient(app)

        res1 = client.post("/api/tts/switch", json={"backend": "chatterbox", "voice": "turbo-4bit"})
        self.assertEqual(res1.status_code, 200)
        self.assertEqual(runtime.config.tts_backend, "chatterbox")
        self.assertEqual(runtime.config.tts_model, "mlx-community/chatterbox-turbo-4bit")
        self.assertEqual(runtime.config.tts_voice, "turbo-4bit")

        res2 = client.post("/api/tts/switch", json={"backend": "chatterbox", "voice": "turbo-fp16"})
        self.assertEqual(res2.status_code, 200)
        self.assertEqual(runtime.config.tts_model, "mlx-community/chatterbox-turbo-fp16")
        self.assertEqual(runtime.config.tts_voice, "turbo-fp16")

    def test_stt_prompt_no_speech_filter_vad_preroll_and_ignore_unmute(self) -> None:
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        import numpy as np

        from dona.audio.vad import EnergyVAD

        # 1. VAD pre-roll is 0.60s so soft leading "Dona" is not clipped
        vad = EnergyVAD()
        self.assertEqual(vad.pre_roll_samples, int(0.60 * 16000))

        # 2. MLXWhisperSTT passes initial_prompt and filters high no_speech_prob hallucinations
        captured_calls: list[dict[str, object]] = []
        fake_outputs = [
            {"text": "Thank you.", "segments": [{"text": "Thank you.", "no_speech_prob": 0.90}]},
            {"text": "Dona, Donna.", "segments": [{"text": "Dona, Donna.", "no_speech_prob": 0.50}]},
            {"text": "Dona, what time is it?", "segments": [{"text": "Dona, what time is it?", "no_speech_prob": 0.12}]},
        ]

        def _fake_transcribe(audio, **kwargs):
            captured_calls.append(dict(kwargs))
            return fake_outputs[len(captured_calls) - 1]

        fake_mlx_whisper = SimpleNamespace(transcribe=_fake_transcribe)
        stt = MLXWhisperSTT(model_repo="mlx-community/whisper-large-v3-turbo", language="en")
        with patch.dict(sys.modules, {"mlx_whisper": fake_mlx_whisper}):
            out_hallucination = stt.transcribe(np.ones(1600, dtype=np.float32) * 0.01)
            out_prompt_echo = stt.transcribe(np.ones(1600, dtype=np.float32) * 0.01)
            out_real = stt.transcribe(np.ones(1600, dtype=np.float32) * 0.05)

        self.assertEqual(out_hallucination, "")
        self.assertEqual(out_prompt_echo, "")
        self.assertEqual(out_real, "Dona, what time is it?")
        self.assertTrue(all(c.get("initial_prompt") == "Dona, Donna." for c in captured_calls))

        # 3. Ignored speech releases VAD immediately with tail_sec=0.0; sleeping empty transcript skips fallback
        runtime, _ = self._make_runtime()
        runtime.stt = SimpleNamespace(transcribe=lambda _a: "Some background chatter")
        runtime.vad.set_speaking = MagicMock()
        runtime._play_failure_fallback = MagicMock()

        asyncio.run(runtime._handle_user_audio(np.ones(16000, dtype=np.float32) * 0.05))
        runtime.vad.set_speaking.assert_any_call(False, tail_sec=0.0)
        runtime._play_failure_fallback.assert_not_called()

        runtime.stt = SimpleNamespace(transcribe=lambda _a: "")
        runtime.vad.set_speaking.reset_mock()
        runtime._play_failure_fallback.reset_mock()
        asyncio.run(runtime._handle_user_audio(np.ones(16000, dtype=np.float32) * 0.05))
        runtime._play_failure_fallback.assert_not_called()
        runtime.vad.set_speaking.assert_any_call(False, tail_sec=0.0)


if __name__ == "__main__":
    unittest.main()
