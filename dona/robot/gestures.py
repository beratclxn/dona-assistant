"""Expressive head, body-yaw, and antenna gestures for Dona on Reachy Mini."""

from __future__ import annotations

import logging
from typing import Any, Optional

import numpy as np

logger = logging.getLogger(__name__)


def _clamp_yaw_deg(rad: Optional[float], max_deg: float = 35.0) -> float:
    if rad is None:
        return 0.0
    deg = float(np.rad2deg(rad))
    # XVF3800 DoA is centered around 0 or pi/2 depending on frame; clamp safely
    return float(max(-max_deg, min(max_deg, deg)))


def perform_gesture(mini: Any, name: str, doa_rad: Optional[float] = None) -> None:
    """Execute a named Dona gesture synchronously on a ReachyMini instance."""
    from reachy_mini.utils import create_head_pose

    try:
        if name == "attentive_listen":
            yaw_deg = _clamp_yaw_deg(doa_rad, max_deg=25.0)
            mini.goto_target(
                head=create_head_pose(roll=12.0, pitch=-5.0, yaw=yaw_deg, degrees=True),
                antennas=np.deg2rad([20.0, 20.0]),
                duration=0.45,
                method="minjerk",
            )
        elif name == "thinking":
            mini.goto_target(
                head=create_head_pose(roll=-6.0, pitch=10.0, yaw=12.0, degrees=True),
                antennas=np.deg2rad([35.0, -15.0]),
                duration=0.5,
                method="minjerk",
            )
        elif name == "calm_idle":
            mini.goto_target(
                head=create_head_pose(roll=0.0, pitch=0.0, yaw=0.0, degrees=True),
                antennas=np.deg2rad([8.0, 8.0]),
                duration=0.6,
                method="minjerk",
            )
        elif name == "worried":
            mini.goto_target(
                head=create_head_pose(roll=8.0, pitch=-4.0, yaw=10.0, degrees=True),
                antennas=np.deg2rad([-25.0, -25.0]),
                duration=0.35,
            )
            mini.goto_target(
                head=create_head_pose(roll=-8.0, pitch=-4.0, yaw=-10.0, degrees=True),
                antennas=np.deg2rad([-30.0, -30.0]),
                duration=0.35,
            )
        elif name == "anxious":
            for yaw in (12.0, -12.0, 8.0):
                mini.goto_target(
                    head=create_head_pose(roll=5.0, pitch=-6.0, yaw=yaw, degrees=True),
                    antennas=np.deg2rad([40.0, -40.0]) if yaw > 0 else np.deg2rad([-40.0, 40.0]),
                    duration=0.25,
                )
        elif name == "scolding":
            mini.goto_target(
                head=create_head_pose(x=10.0, roll=0.0, pitch=-8.0, yaw=0.0, mm=True, degrees=True),
                antennas=np.deg2rad([45.0, 45.0]),
                duration=0.35,
            )
            mini.goto_target(
                head=create_head_pose(x=12.0, roll=0.0, pitch=-14.0, yaw=0.0, mm=True, degrees=True),
                antennas=np.deg2rad([55.0, 55.0]),
                duration=0.25,
            )
        elif name == "smoke_alarm":
            for yaw in (25.0, -25.0, 20.0, -20.0, 0.0):
                mini.goto_target(
                    head=create_head_pose(z=8.0, pitch=8.0, yaw=yaw, mm=True, degrees=True),
                    antennas=np.deg2rad([60.0, -60.0]) if yaw >= 0 else np.deg2rad([-60.0, 60.0]),
                    duration=0.22,
                )
        elif name == "empty_room_callout":
            mini.goto_target(
                head=create_head_pose(yaw=30.0, pitch=4.0, degrees=True),
                antennas=np.deg2rad([35.0, 35.0]),
                duration=0.6,
            )
            mini.goto_target(
                head=create_head_pose(yaw=-30.0, pitch=4.0, degrees=True),
                antennas=np.deg2rad([35.0, 35.0]),
                duration=0.8,
            )
            mini.goto_target(
                head=create_head_pose(yaw=0.0, pitch=0.0, degrees=True),
                antennas=np.deg2rad([15.0, 15.0]),
                duration=0.5,
            )
        else:
            logger.debug("Unknown gesture %r; ignoring.", name)
    except Exception as exc:
        logger.debug("Gesture %r failed: %s", name, exc)
