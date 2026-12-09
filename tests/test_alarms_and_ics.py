"""Unit tests for Dona AlarmManager, voice parser, chime synthesis, and ICS calendar sync."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from starlette.testclient import TestClient

from dona.brain.alarms import AlarmManager, parse_alarm_command, synthesize_alarm_chime
from dona.brain.state import DonaStateMachine
from dona.config import DonaConfig
from dona.main import DonaRuntime
from dona.robot.controller import DesktopFallbackRobot
from dona.sensors.calendar_ics import ICSCalendarManager, parse_ics_text
from dona.sensors.serial_bridge import MockSensorBridge
from dona.sensors.weather import WeatherFetcher
from dona.web.server import create_admin_app
from dona.web.telemetry import TelemetryHub


class TestAlarmsAndICS(unittest.TestCase):
    def test_alarm_manager_lifecycle_escalation_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp) / "alarms.json"
            base = datetime(2026, 12, 9, 10, 0, 0)

            mgr = AlarmManager(storage_path=store)
            a1 = mgr.add_alarm_at(9, 30, label="Morning Class", now=base)
            # 09:30 already passed at 10:00 -> rolls to next day
            self.assertEqual(a1.trigger_at.day, 10)

            t1 = mgr.add_timer(5.0, label="Tea", now=base)
            self.assertEqual(t1.trigger_at, base + timedelta(minutes=5))

            # Reload from disk
            reloaded = AlarmManager(storage_path=store)
            self.assertEqual(len(reloaded.list_active(base)), 2)

            # Trigger timer & test escalation
            due1 = reloaded.poll_due(now_wall=base + timedelta(minutes=5, seconds=1), now_mono=100.0, repeat_interval_sec=15.0)
            self.assertIsNotNone(due1)
            assert due1 is not None
            self.assertEqual(due1.ring_count, 1)
            self.assertEqual(reloaded.mood_for_ring_count(due1.ring_count), "calm")
            self.assertTrue(reloaded.has_ringing())

            # Before repeat interval: None
            self.assertIsNone(reloaded.poll_due(now_wall=base + timedelta(minutes=5, seconds=5), now_mono=105.0, repeat_interval_sec=15.0))

            # Subsequent rings escalate mood
            due2 = reloaded.poll_due(now_wall=base + timedelta(minutes=5, seconds=20), now_mono=120.0, repeat_interval_sec=15.0)
            self.assertIsNotNone(due2)
            assert due2 is not None
            self.assertEqual(reloaded.mood_for_ring_count(due2.ring_count), "worried")

            due3 = reloaded.poll_due(now_wall=base + timedelta(minutes=5, seconds=40), now_mono=140.0, repeat_interval_sec=15.0)
            assert due3 is not None
            self.assertEqual(reloaded.mood_for_ring_count(due3.ring_count), "anxious")

            due4 = reloaded.poll_due(now_wall=base + timedelta(minutes=6, seconds=0), now_mono=160.0, repeat_interval_sec=15.0)
            assert due4 is not None
            self.assertEqual(reloaded.mood_for_ring_count(due4.ring_count), "scolding")

            # Snooze resets ringing and shifts trigger time
            snoozed = reloaded.snooze_alarm(minutes=5, now=base + timedelta(minutes=6))
            self.assertEqual(len(snoozed), 1)
            self.assertFalse(reloaded.has_ringing())
            self.assertEqual(snoozed[0].trigger_at, base + timedelta(minutes=11))

            # Trigger again then dismiss
            reloaded.poll_due(now_wall=base + timedelta(minutes=11, seconds=1), now_mono=200.0, repeat_interval_sec=15.0)
            dismissed = reloaded.dismiss_alarm()
            self.assertEqual(len(dismissed), 1)
            self.assertFalse(reloaded.has_ringing())

    def test_synthesize_alarm_chime(self) -> None:
        audio, sr = synthesize_alarm_chime(urgent=False)
        self.assertEqual(sr, 24000)
        self.assertEqual(audio.dtype, np.float32)
        self.assertGreater(len(audio), 10000)

        urgent_audio, _ = synthesize_alarm_chime(urgent=True)
        self.assertGreater(len(urgent_audio), 5000)

    def test_parse_alarm_command_english(self) -> None:
        self.assertEqual(
            parse_alarm_command("Dona, set an alarm for 07:30"),
            {"action": "set_at", "hour": 7, "minute": 30, "label": "Alarm"},
        )
        self.assertEqual(
            parse_alarm_command("wake me up at 8 pm"),
            {"action": "set_at", "hour": 20, "minute": 0, "label": "Alarm"},
        )
        self.assertEqual(
            parse_alarm_command("set a timer for 5 minutes"),
            {"action": "set_in", "minutes": 5.0, "label": "Timer"},
        )
        self.assertEqual(
            parse_alarm_command("set timer for 30 seconds"),
            {"action": "set_in", "minutes": 0.5, "label": "Timer"},
        )
        self.assertEqual(
            parse_alarm_command("cancel all alarms"),
            {"action": "cancel_all"},
        )
        self.assertEqual(
            parse_alarm_command("stop the alarm"),
            {"action": "stop"},
        )
        # Ringing voice shortcuts without needing wake word
        self.assertEqual(parse_alarm_command("I'm up stop!", has_ringing=True), {"action": "stop"})
        self.assertEqual(parse_alarm_command("snooze 10 minutes", has_ringing=True), {"action": "snooze", "minutes": 10})
        self.assertIsNone(parse_alarm_command("how is the weather today?", has_ringing=False))

    def test_ics_parsing_rrule_exdate_and_folder_sync(self) -> None:
        win_start = datetime(2026, 12, 9, 8, 0, 0)  # Wednesday
        win_end = datetime(2026, 12, 11, 20, 0, 0)   # Friday
        utc_sample = datetime(2026, 12, 9, 13, 0, 0, tzinfo=timezone.utc)
        expected_local = utc_sample.astimezone().replace(tzinfo=None)

        ics_body = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:ev-utc-1\r\n"
            "DTSTART:20261209T130000Z\r\n"
            "SUMMARY:Robotics\\, Team Sync\r\n"
            "END:VEVENT\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:ev-tz-2\r\n"
            "DTSTART;TZID=Europe/Istanbul:20261209T153000\r\n"
            "SUMMARY:Embedded Lab\r\n"
            "END:VEVENT\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:ev-allday-3\r\n"
            "DTSTART;VALUE=DATE:20261210\r\n"
            "SUMMARY:Project Demo Day\r\n"
            "END:VEVENT\r\n"
            "BEGIN:VEVENT\r\n"
            "UID:ev-rec-4\r\n"
            "DTSTART:20261207T100000\r\n"
            "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR\r\n"
            "EXDATE:20261211T100000\r\n"
            "SUMMARY:Standup\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        events = parse_ics_text(ics_body, "cal.ics", win_start, win_end)
        titles = [e.title for e in events]
        self.assertIn("Robotics, Team Sync", titles)
        self.assertIn("Embedded Lab", titles)
        self.assertIn("Project Demo Day", titles)
        # Wednesday Standup included, Friday Standup excluded by EXDATE
        standups = [e for e in events if e.title == "Standup"]
        self.assertEqual(len(standups), 1)
        self.assertEqual(standups[0].due_at, datetime(2026, 12, 9, 10, 0, 0))
        utc_ev = [e for e in events if e.title == "Robotics, Team Sync"][0]
        self.assertEqual(utc_ev.due_at, expected_local)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cal_dir = tmp_dir / "cals"
            cal_dir.mkdir()
            now = datetime.now().replace(second=0, microsecond=0)
            soon = now + timedelta(minutes=25)
            (cal_dir / "work.ics").write_text(
                "BEGIN:VCALENDAR\n"
                "BEGIN:VEVENT\n"
                "UID:soon-1\n"
                f"DTSTART:{soon.strftime('%Y%m%dT%H%M%S')}\n"
                "SUMMARY:Advisor Meeting\n"
                "END:VEVENT\n"
                "END:VCALENDAR\n",
                encoding="utf-8",
            )

            cfg = DonaConfig()
            state = DonaStateMachine(config=cfg)
            state.add_schedule_item("Manual Reminder", now + timedelta(minutes=15), source="manual")

            cal_mgr = ICSCalendarManager(config_path=tmp_dir / "cal_cfg.json")
            bad = cal_mgr.set_folder(str(tmp_dir / "nonexistent"), state=state)
            self.assertFalse(bad["ok"])

            good = cal_mgr.set_folder(str(cal_dir), state=state)
            self.assertTrue(good["ok"])
            self.assertEqual(good["calendar"]["files_count"], 1)
            self.assertEqual(good["calendar"]["events_count"], 1)
            self.assertEqual(len(state.schedule), 2)

            # Acknowledge ICS event, re-sync preserves ack and manual reminder
            ics_item = [it for it in state.schedule if it.source == "ics"][0]
            ics_item.acknowledged = True
            cal_mgr.sync(state, now=now)
            ics_item_after = [it for it in state.schedule if it.source == "ics"][0]
            self.assertTrue(ics_item_after.acknowledged)
            self.assertEqual(len([it for it in state.schedule if it.source == "manual"]), 1)

    def test_alarm_and_calendar_admin_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = DonaConfig(cache_dir=tmp_dir)
            sensors = MockSensorBridge(warmup_samples=2)
            sensors._emit_once()
            runtime = DonaRuntime(
                config=cfg,
                robot=DesktopFallbackRobot(),
                sensors=sensors,
                weather=WeatherFetcher(lat=cfg.weather_lat, lon=cfg.weather_lon, city="Istanbul"),
                state=DonaStateMachine(config=cfg),
                llm=None,
                tts=None,
                stt=None,
                fillers=None,
                hub=TelemetryHub(),
                ui_only=True,
            )
            app = create_admin_app(runtime, runtime.hub)
            client = TestClient(app)

            # Create alarm via REST
            res_create = client.post("/api/alarms", json={"label": "Lab", "time_hm": "08:45"})
            self.assertEqual(res_create.status_code, 200)
            alarm_id = res_create.json()["alarm"]["id"]

            # Create via /api/chat natural language
            res_chat = client.post("/api/chat", json={"text": "set a timer for 10 minutes"})
            self.assertEqual(res_chat.status_code, 200)
            self.assertIn("timer", res_chat.json()["reply"].lower())
            self.assertEqual(len(runtime.alarms.list_active()), 2)

            # Snooze, stop, delete
            res_snooze = client.post(f"/api/alarms/{alarm_id}/snooze", json={"minutes": 5})
            self.assertEqual(res_snooze.status_code, 200)
            res_stop = client.post(f"/api/alarms/{alarm_id}/stop")
            self.assertEqual(res_stop.status_code, 200)

            rem_id = runtime.alarms.list_active()[0]["id"]
            self.assertEqual(client.delete(f"/api/alarms/{rem_id}").status_code, 200)

            # Calendar folder REST API
            cal_dir = tmp_dir / "ics_folder"
            cal_dir.mkdir()
            soon = datetime.now() + timedelta(minutes=20)
            (cal_dir / "demo.ics").write_text(
                "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:api-1\n"
                f"DTSTART:{soon.strftime('%Y%m%dT%H%M%S')}\nSUMMARY:CS101\nEND:VEVENT\nEND:VCALENDAR\n",
                encoding="utf-8",
            )
            self.assertEqual(client.post("/api/calendar/folder", json={"folder": str(tmp_dir / "missing")}).status_code, 400)
            res_cal = client.post("/api/calendar/folder", json={"folder": str(cal_dir)})
            self.assertEqual(res_cal.status_code, 200)
            self.assertEqual(res_cal.json()["calendar"]["events_count"], 1)
            self.assertEqual(client.post("/api/calendar/sync").status_code, 200)

            snap = client.get("/api/state").json()
            self.assertEqual(snap["calendar"]["events_count"], 1)
            self.assertEqual(snap["brain"]["schedule"][0]["source"], "ics")

            # Upload & delete .ics via native file picker REST API
            later = datetime.now() + timedelta(minutes=35)
            ics_payload = (
                "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:up-1\n"
                f"DTSTART:{later.strftime('%Y%m%dT%H%M%S')}\nSUMMARY:Uploaded Dentist\nEND:VEVENT\nEND:VCALENDAR\n"
            )
            res_up = client.post("/api/calendar/upload", json={"filename": "dentist.ics", "content": ics_payload})
            self.assertEqual(res_up.status_code, 200)
            self.assertEqual(res_up.json()["filename"], "dentist.ics")
            self.assertIn("dentist.ics", res_up.json()["calendar"]["files"])
            self.assertEqual(res_up.json()["calendar"]["events_count"], 2)

            res_bad_up = client.post("/api/calendar/upload", json={"filename": "bad.ics", "content": "not valid"})
            self.assertEqual(res_bad_up.status_code, 400)

            res_del = client.delete("/api/calendar/files/dentist.ics")
            self.assertEqual(res_del.status_code, 200)
            self.assertNotIn("dentist.ics", res_del.json()["calendar"]["files"])
            self.assertEqual(res_del.json()["calendar"]["events_count"], 1)

            html = client.get("/").text
            self.assertIn("Select .ics File(s)", html)
            self.assertIn("ics-file-input", html)


if __name__ == "__main__":
    unittest.main()
