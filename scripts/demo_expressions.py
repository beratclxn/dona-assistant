"""Demo script playing every Dona Reachy Mini expression category once."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys
import time
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dona.config import DonaConfig
from dona.robot.controller import ReachyMiniRobot
from dona.robot.expression_manager import ExpressionManager

logger = logging.getLogger("demo_expressions")

# Canonical demonstration scenarios covering all 15 expression categories.
DEMO_STEPS: list[dict[str, Any]] = [
    {
        "category": "idle",
        "label": "Living idle motion (subtle breathing + micro-glances + antenna sway)",
        "line": "(Calm breathing and gentle awareness while idle...)",
    },
    {
        "category": "sees_you",
        "label": "User walks into the room (PIR)",
        "line": "There's my sweetheart!",
    },
    {
        "category": "listening",
        "label": "Idle while user speaks",
        "line": "(Small attentive nods while you talk...)",
    },
    {
        "category": "thinking",
        "label": "Taking too long to reply (LLM latency mask)",
        "line": "Hmm... let me see, honey...",
    },
    {
        "category": "disagreeing",
        "label": "When disagreeing",
        "line": "Oh no, no, no. You're eating lunch, kiddo.",
    },
    {
        "category": "disapproving",
        "label": "When disapproving",
        "line": "Put that phone down this instant!",
    },
    {
        "category": "embarrassed",
        "label": "Worried / flustered / embarrassed",
        "line": "Well... how was I supposed to know, sweetheart?",
    },
    {
        "category": "suspicious",
        "label": "Gas sensor rises slowly (slow curious1 0.7x + hold + side-eye)",
        "line": "Hmm... what's that smell? Have you been smoking?",
    },
    {
        "category": "sudden_change",
        "event_type": "surprised",
        "label": "Sudden sensor change (temperature drop / light on at night)",
        "line": "Whoa! What on earth just changed in here?",
    },
    {
        "category": "sudden_change",
        "event_type": "fear",
        "label": "Smoke / gas spike",
        "line": "FIRE?! Oh my goodness! Open a window right now!",
    },
    {
        "category": "sudden_change",
        "event_type": "furious",
        "label": "User-caused smoke (cigarette confirmed)",
        "line": "Have you been smoking inside again?! Put that out!",
    },
    {
        "category": "sudden_change",
        "event_type": "oops",
        "extra_categories": ["embarrassed"],
        "label": "False alarm (perfume)",
        "line": "Oh, perfume?! Well... how was I supposed to know?",
    },
    {
        "category": "calming_down",
        "label": "User says 'calm down, mom'",
        "line": "Alright, alright... deep breaths.",
    },
    {
        "category": "funny_idiom",
        "label": "Funny idiom / rainy day joke",
        "line": "It's raining cats and dogs, honey!",
    },
    {
        "category": "being_late",
        "step": 0,
        "label": "Late escalation step 1 (15 min left)",
        "line": "Keys? Wallet? Umbrella?",
    },
    {
        "category": "being_late",
        "step": 1,
        "label": "Late escalation step 2 (5 min left)",
        "line": "Come on, shoes on!",
    },
    {
        "category": "being_late",
        "step": 2,
        "label": "Late escalation step 3 (departure time)",
        "line": "Did you forget something?",
    },
    {
        "category": "being_late",
        "step": 3,
        "label": "Late escalation step 4 (overdue)",
        "line": "You're LATE!",
    },
    {
        "category": "obeyed",
        "label": "User obeys (drank water / turned off alarm)",
        "line": "That's my good kiddo!",
    },
    {
        "category": "sad_ignored",
        "label": "Ignored for hours / empty room",
        "line": "Nobody talks to their mother anymore...",
    },
    {
        "category": "stt_tts_failure",
        "label": "STT / TTS failure fallback",
        "line": "Sorry honey, I didn't catch that, you know my ears aren't what they used to be.",
    },
    {
        "category": "morning_alarm",
        "step": 0,
        "label": "Morning alarm (initial ring)",
        "line": "Rise and shine, sunshine!",
    },
    {
        "category": "morning_alarm",
        "step": 1,
        "label": "Morning alarm (1st snooze)",
        "line": "Come on now, honey, time to get out of bed.",
    },
    {
        "category": "morning_alarm",
        "step": 2,
        "label": "Morning alarm (2nd snooze)",
        "line": "Really, kiddo? Twice now?",
    },
    {
        "category": "morning_alarm",
        "step": 3,
        "label": "Morning alarm (3rd snooze)",
        "line": "Sweetheart, you're going to be late!",
    },
    {
        "category": "morning_alarm",
        "step": 4,
        "label": "Morning alarm (4th snooze)",
        "line": "GET UP THIS INSTANT!",
    },
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Play each Dona Reachy Mini expression category once.")
    parser.add_argument("--dry-run", action="store_true", help="Print resolved moves without connecting to Reachy Mini.")
    parser.add_argument("--strict", action="store_true", help="Fail if no Reachy Mini daemon is reachable.")
    parser.add_argument("--category", type=str, default=None, help="Play only the specified expression category.")
    parser.add_argument("--pause", type=float, default=None, help="Seconds to pause between moves.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    config = DonaConfig.from_env()
    robot: Optional[ReachyMiniRobot] = None
    dry_run = bool(args.dry_run)

    if not dry_run:
        robot = ReachyMiniRobot(media_backend=config.reachy_media_backend)
        try:
            robot.connect()
        except Exception as exc:
            if args.strict:
                logger.error("Failed connecting to Reachy Mini daemon: %s", exc)
                return 1
            logger.warning("Reachy Mini daemon unavailable (%s); continuing in dry-run mode.", exc)
            robot = None
            dry_run = True

    pause_sec = float(args.pause) if args.pause is not None else (0.0 if dry_run else 0.75)

    mgr = ExpressionManager(
        robot=robot,
        config_path=config.expressions_config_path or None,
        primary_dataset=config.emotions_dataset,
        side_eye_dataset=config.side_eye_dataset,
        dry_run=dry_run,
    )

    seen_categories: set[str] = set()
    try:
        items = [
            step
            for step in DEMO_STEPS
            if args.category is None or step["category"] == args.category
        ]
        if not items:
            logger.error("No demo steps match category '%s'. Available: %s", args.category, ", ".join(mgr.list_categories()))
            return 2

        for idx, item in enumerate(items, start=1):
            cat = str(item["category"])
            seen_categories.add(cat)
            res = mgr.play(
                cat,
                event_type=item.get("event_type"),
                step=item.get("step"),
                extra_categories=item.get("extra_categories"),
                blocking=True,
            )
            step_desc = ", ".join(
                f"{s.name} ({s.speed:.1f}x + {s.hold_sec:.1f}s hold)" if (s.speed != 1.0 or s.hold_sec > 0.0) else s.name
                for s in res.steps
            )
            print(
                f"[{idx:02d}/{len(items):02d}] {cat:<16} | {item['label']}\n"
                f"          moves=[{step_desc}] | priority={res.priority} | line=\"{item['line']}\""
            )
            if pause_sec > 0.0:
                time.sleep(pause_sec)

        mgr.reset_escalation("being_late")
        mgr.reset_escalation("morning_alarm")
        print(f"\nCompleted {len(items)} expression step(s) across {len(seen_categories)} category/categories.")
        return 0
    finally:
        mgr.close()
        if robot is not None:
            robot.close()


if __name__ == "__main__":
    raise SystemExit(main())
