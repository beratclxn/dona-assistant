"""Generate crisp sunny-side-up egg icons (.png, .ico, .icns) for Update Dona."""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

import cv2
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ICONS_DIR = PROJECT_ROOT / "assets" / "icons"


def render_sunny_egg_rgba(size: int = 512) -> np.ndarray:
    """Render an anti-aliased sunny-side-up fried egg on a transparent RGBA canvas."""
    s = int(size)
    ss = s * 2  # 2x supersample for crisp edges
    yy, xx = np.mgrid[0:ss, 0:ss].astype(np.float32)
    nx = (xx - ss * 0.5) / (ss * 0.5)
    ny = (yy - ss * 0.5) / (ss * 0.5)

    # Organic wavy egg-white radial boundary + slight tilt so it feels natural
    ang = np.arctan2(ny, nx)
    r_white = np.sqrt((nx * 1.03) ** 2 + (ny * 1.10) ** 2)
    wobble = (
        0.065 * np.sin(3.0 * ang + 0.6)
        + 0.045 * np.cos(5.0 * ang - 0.9)
        + 0.025 * np.sin(7.0 * ang + 1.8)
    )
    white_edge = 0.80 + wobble

    # Soft drop shadow shifted slightly down-right
    sx = nx - 0.03
    sy = ny - 0.055
    r_shadow = np.sqrt((sx * 1.02) ** 2 + (sy * 1.09) ** 2)
    s_ang = np.arctan2(sy, sx)
    s_edge = 0.81 + (
        0.065 * np.sin(3.0 * s_ang + 0.6)
        + 0.045 * np.cos(5.0 * s_ang - 0.9)
        + 0.025 * np.sin(7.0 * s_ang + 1.8)
    )
    shadow_alpha = np.clip((s_edge + 0.07 - r_shadow) / 0.08, 0.0, 1.0) * 0.24

    px = 2.0 / float(ss)
    white_alpha = np.clip((white_edge - r_white) / (px * 2.5), 0.0, 1.0)

    # Egg white gradient: warm ivory center transitioning to subtly toasted golden-cream rim
    dist_ratio = np.clip(r_white / np.maximum(white_edge, 1e-4), 0.0, 1.0)
    crispy_ring = np.clip((dist_ratio - 0.86) / 0.14, 0.0, 1.0)
    white_r = 255.0 - 12.0 * crispy_ring - 4.0 * (dist_ratio ** 2)
    white_g = 253.0 - 24.0 * crispy_ring - 6.0 * (dist_ratio ** 2)
    white_b = 247.0 - 44.0 * crispy_ring - 10.0 * (dist_ratio ** 2)

    # Subtle yolk contact shadow on the white
    yx = nx + 0.035
    yy_off = ny + 0.025
    r_yolk = np.sqrt(yx ** 2 + yy_off ** 2)
    yolk_radius = 0.345
    yolk_halo = np.exp(-((np.maximum(0.0, r_yolk - yolk_radius + 0.02)) / 0.085) ** 2) * 0.14
    white_r = white_r * (1.0 - yolk_halo * 0.4)
    white_g = white_g * (1.0 - yolk_halo * 0.65)
    white_b = white_b * (1.0 - yolk_halo * 1.1)

    # Yolk dome
    yolk_alpha = np.clip((yolk_radius - r_yolk) / (px * 2.2), 0.0, 1.0)
    yr = np.clip(r_yolk / yolk_radius, 0.0, 1.0)
    # Offset highlight dome shading (upper-left bright gold -> lower-right rich amber-orange)
    light_dot = np.clip((-yx * 0.55 - yy_off * 0.70) / yolk_radius, -1.0, 1.0)
    yolk_r = np.clip(255.0 - 10.0 * (yr ** 2), 0, 255)
    yolk_g = np.clip(198.0 + 26.0 * light_dot - 38.0 * (yr ** 2.2), 0, 255)
    yolk_b = np.clip(24.0 + 28.0 * np.maximum(0.0, light_dot) - 18.0 * (yr ** 1.6), 0, 255)

    # Glossy crescent specular highlight + small secondary sparkle
    hx = (yx + 0.115) * math.cos(-0.6) - (yy_off + 0.115) * math.sin(-0.6)
    hy = (yx + 0.115) * math.sin(-0.6) + (yy_off + 0.115) * math.cos(-0.6)
    hi1 = np.exp(-((hx / 0.11) ** 2 + (hy / 0.048) ** 2))
    hi1 = np.where(hi1 > 0.38, np.clip((hi1 - 0.38) / 0.28, 0.0, 1.0), 0.0) * 0.85

    hx2 = yx + 0.015
    hy2 = yy_off + 0.175
    hi2 = np.clip((0.032 - np.sqrt(hx2 ** 2 + hy2 ** 2)) / 0.014, 0.0, 1.0) * 0.70
    spec = np.clip(hi1 + hi2, 0.0, 0.90) * yolk_alpha

    # Composite over transparent canvas (BGRA for cv2)
    out_r = np.zeros_like(nx)
    out_g = np.zeros_like(nx)
    out_b = np.zeros_like(nx)
    out_a = np.zeros_like(nx)

    # Shadow base (warm dark cocoa)
    out_r, out_g, out_b = 70.0 * (1 - white_alpha) + white_r * white_alpha, 35.0 * (1 - white_alpha) + white_g * white_alpha, 40.0 * (1 - white_alpha) + white_b * white_alpha
    # Keep straight RGB on transparent background by blending shadow into white carefully
    comb_a = np.clip(shadow_alpha * (1.0 - white_alpha) + white_alpha, 0.0, 1.0)
    sh_only = shadow_alpha * (1.0 - white_alpha)
    denom = np.maximum(comb_a, 1e-6)
    out_r = (65.0 * sh_only + white_r * white_alpha) / denom
    out_g = (32.0 * sh_only + white_g * white_alpha) / denom
    out_b = (38.0 * sh_only + white_b * white_alpha) / denom
    out_a = comb_a

    # Blend yolk over white
    out_r = out_r * (1.0 - yolk_alpha) + yolk_r * yolk_alpha
    out_g = out_g * (1.0 - yolk_alpha) + yolk_g * yolk_alpha
    out_b = out_b * (1.0 - yolk_alpha) + yolk_b * yolk_alpha
    out_a = np.clip(out_a + yolk_alpha * (1.0 - out_a), 0.0, 1.0)

    # Blend glossy highlight
    out_r = out_r * (1.0 - spec) + 255.0 * spec
    out_g = out_g * (1.0 - spec) + 253.0 * spec
    out_b = out_b * (1.0 - spec) + 245.0 * spec

    bgra_hi = np.stack(
        [
            np.clip(out_b, 0, 255),
            np.clip(out_g, 0, 255),
            np.clip(out_r, 0, 255),
            np.clip(out_a * 255.0, 0, 255),
        ],
        axis=-1,
    ).astype(np.uint8)
    return cv2.resize(bgra_hi, (s, s), interpolation=cv2.INTER_AREA)


def write_ico(bgra_512: np.ndarray, ico_path: Path) -> None:
    """Write a multi-size PNG-compressed Windows .ico file."""
    sizes = (16, 32, 48, 64, 128, 256)
    png_blobs: list[tuple[int, bytes]] = []
    for sz in sizes:
        resized = cv2.resize(bgra_512, (sz, sz), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".png", resized)
        if not ok:
            raise RuntimeError(f"Failed encoding PNG frame size {sz}")
        png_blobs.append((sz, bytes(buf)))

    header = struct.pack("<HHH", 0, 1, len(png_blobs))
    offset = 6 + 16 * len(png_blobs)
    entries: list[bytes] = []
    for sz, blob in png_blobs:
        w_byte = 0 if sz >= 256 else sz
        h_byte = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", w_byte, h_byte, 0, 0, 1, 32, len(blob), offset))
        offset += len(blob)

    ico_path.write_bytes(header + b"".join(entries) + b"".join(b for _, b in png_blobs))


def build_all_icons() -> None:
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    bgra_512 = render_sunny_egg_rgba(512)
    png_path = ICONS_DIR / "sunny_egg.png"
    ico_path = ICONS_DIR / "sunny_egg.ico"
    icns_path = ICONS_DIR / "sunny_egg.icns"

    cv2.imwrite(str(png_path), bgra_512)
    write_ico(bgra_512, ico_path)

    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "sunny_egg.iconset"
        iconset.mkdir()
        targets = [
            ("icon_16x16.png", 16),
            ("icon_16x16@2x.png", 32),
            ("icon_32x32.png", 32),
            ("icon_32x32@2x.png", 64),
            ("icon_128x128.png", 128),
            ("icon_128x128@2x.png", 256),
            ("icon_256x256.png", 256),
            ("icon_256x256@2x.png", 512),
            ("icon_512x512.png", 512),
            ("icon_512x512@2x.png", 512),
        ]
        for fname, sz in targets:
            img = bgra_512 if sz == 512 else cv2.resize(bgra_512, (sz, sz), interpolation=cv2.INTER_AREA)
            cv2.imwrite(str(iconset / fname), img)

        iconutil = shutil.which("iconutil")
        if iconutil:
            subprocess.run([iconutil, "-c", "icns", str(iconset), "-o", str(icns_path)], check=True)

    print(f"Generated icons in {ICONS_DIR}")


if __name__ == "__main__":
    build_all_icons()
