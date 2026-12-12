#!/usr/bin/env python3
"""
Export separate Top (F.Cu Red) and Bottom (B.Cu Blue, Mirrored) SVG/PNG/PDF views
and compose a side-by-side PNG diagram from dona-wiring.kicad_pcb without any
overlapping red/blue traces.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import tempfile

HW_DIR = os.path.dirname(os.path.abspath(__file__))
PCB_PATH = os.path.join(HW_DIR, "dona-wiring.kicad_pcb")
KICAD_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"

TOP_LAYERS = "F.Cu,F.SilkS,F.Fab,Edge.Cuts,Dwgs.User,Cmts.User"
BOT_LAYERS = "B.Cu,B.Fab,Edge.Cuts,Dwgs.User"


def extract_svg_body(svg_path: str) -> str:
    """Extract drawable <g>...</g> body from a kicad-cli exported SVG."""
    with open(svg_path, encoding="utf-8") as f:
        raw = f.read()
    m_start = re.search(r"<g\b", raw)
    m_end = raw.rfind("</svg>")
    if not m_start or m_end == -1:
        raise ValueError(f"Unexpected SVG structure in {svg_path}")
    return raw[m_start.start() : m_end].strip()


def build_single_panel_svg(
    title: str,
    banner_fill: str,
    banner_stroke: str,
    title_fill: str,
    svg_body: str,
    tx: float,
    ty: float,
) -> str:
    """Wrap a single KiCad SVG layer export into a clean white-backed 92x52 mm SVG."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" version="1.1"
     width="92mm" height="52mm" viewBox="0 0 92 52">
  <rect x="0" y="0" width="92" height="52" fill="#FFFFFF"/>
  <rect x="2" y="1.5" width="88" height="5.8" rx="1.1"
        fill="{banner_fill}" stroke="{banner_stroke}" stroke-width="0.25"/>
  <text x="46" y="5.25" text-anchor="middle"
        font-family="Helvetica Neue, Arial, sans-serif" font-size="2.35"
        font-weight="700" fill="{title_fill}">{title}</text>
  <g transform="translate({tx}, {ty})">
{svg_body}
  </g>
</svg>
"""


def build_side_by_side_svg(top_body: str, bot_body: str) -> str:
    """Compose Top (Red) on Left and Bottom Mirrored (Blue) on Right, 188x55 mm."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" version="1.1"
     width="188mm" height="55mm" viewBox="0 0 188 55">
  <rect x="0" y="0" width="188" height="55" fill="#FFFFFF"/>

  <!-- Left Panel Header: Top Side (Red F.Cu) -->
  <rect x="2" y="1.5" width="88" height="6.0" rx="1.2"
        fill="#FEF2F2" stroke="#FCA5A5" stroke-width="0.25"/>
  <text x="46" y="5.35" text-anchor="middle"
        font-family="Helvetica Neue, Arial, sans-serif" font-size="2.45"
        font-weight="700" fill="#991B1B">1. TOP SIDE — RED WIRES ONLY (F.Cu)</text>

  <!-- Vertical Center Divider -->
  <line x1="94" y1="1.8" x2="94" y2="49.8"
        stroke="#CBD5E1" stroke-width="0.35" stroke-dasharray="1.2,1.0"/>

  <!-- Right Panel Header: Bottom Side Mirrored (Blue B.Cu) -->
  <rect x="98" y="1.5" width="88" height="6.0" rx="1.2"
        fill="#EFF6FF" stroke="#93C5FD" stroke-width="0.25"/>
  <text x="142" y="5.35" text-anchor="middle"
        font-family="Helvetica Neue, Arial, sans-serif" font-size="2.35"
        font-weight="700" fill="#1E3A8A">2. BOTTOM SIDE (MIRRORED) — BLUE WIRES ONLY (B.Cu)</text>

  <!-- Left Panel Board (Top F.Cu: x 0..85.27 -> 3.35..88.62) -->
  <g transform="translate(3.35, 9.0)">
{top_body}
  </g>

  <!-- Right Panel Board (Bottom B.Cu Mirrored: x -15.29..69.98 -> 99.36..184.63) -->
  <g transform="translate(114.65, 9.0)">
{bot_body}
  </g>

  <!-- Footer Legend -->
  <text x="94" y="52.6" text-anchor="middle"
        font-family="Helvetica Neue, Arial, sans-serif" font-size="1.95"
        font-weight="500" fill="#475569">Option 1 All-Flat 3x7 cm (24x10) Perfboard  •  RED = Top Side (F.Cu)  •  BLUE = Bottom Solder Side Mirrored (B.Cu)  •  F20 = I2C_SDA Pass-Thru Hole</text>
</svg>
"""


def render_svg_to_png(
    svg_path: str,
    out_png_path: str,
    view_w: float,
    view_h: float,
    size: int = 3200,
) -> tuple[int, int]:
    """Rasterize SVG with macOS qlmanage, crop square padding, and return (width, height)."""
    tmp_dir = os.path.dirname(svg_path)
    subprocess.run(
        ["qlmanage", "-t", "-s", str(size), "-o", tmp_dir, svg_path],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    rendered = os.path.join(tmp_dir, os.path.basename(svg_path) + ".png")
    target_h = min(size, round(size * view_h / view_w))
    subprocess.run(
        [
            "sips",
            "--cropOffset",
            "1",
            "1",
            "-c",
            str(target_h),
            str(size),
            rendered,
            "--out",
            out_png_path,
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    info = subprocess.check_output(
        ["sips", "-g", "pixelWidth", "-g", "pixelHeight", out_png_path],
        text=True,
    )
    w = int(re.search(r"pixelWidth:\s*(\d+)", info).group(1))
    h = int(re.search(r"pixelHeight:\s*(\d+)", info).group(1))
    return w, h


def main() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="dona_perf_")
    try:
        top_raw = os.path.join(tmp_dir, "perf-top-red.svg")
        bot_raw = os.path.join(tmp_dir, "perf-bot-blue.svg")

        subprocess.run(
            [
                KICAD_CLI,
                "pcb",
                "export",
                "svg",
                "--layers",
                TOP_LAYERS,
                "--mode-single",
                "--page-size-mode",
                "2",
                "--exclude-drawing-sheet",
                "--drill-shape-opt",
                "2",
                "-o",
                top_raw,
                PCB_PATH,
            ],
            check=True,
        )
        subprocess.run(
            [
                KICAD_CLI,
                "pcb",
                "export",
                "svg",
                "--layers",
                BOT_LAYERS,
                "--mode-single",
                "--mirror",
                "--page-size-mode",
                "2",
                "--exclude-drawing-sheet",
                "--drill-shape-opt",
                "2",
                "-o",
                bot_raw,
                PCB_PATH,
            ],
            check=True,
        )

        # Update multipage PDF (Page 1 = Top F.Cu, Page 2 = Bottom B.Cu)
        pdf_out = os.path.join(HW_DIR, "dona-perfboard-3x7.pdf")
        subprocess.run(
            [
                KICAD_CLI,
                "pcb",
                "export",
                "pdf",
                "--mode-multipage",
                "--layers",
                "F.Cu,B.Cu",
                "--common-layers",
                "Edge.Cuts,Dwgs.User",
                "-o",
                pdf_out,
                PCB_PATH,
            ],
            check=True,
        )

        top_body = extract_svg_body(top_raw)
        bot_body = extract_svg_body(bot_raw)

        top_svg = os.path.join(tmp_dir, "perf-top-clean.svg")
        bot_svg = os.path.join(tmp_dir, "perf-bot-clean.svg")
        sbs_svg = os.path.join(tmp_dir, "perf-side-by-side.svg")

        with open(top_svg, "w", encoding="utf-8") as f:
            f.write(
                build_single_panel_svg(
                    title="1. TOP SIDE — RED WIRES ONLY (F.Cu)",
                    banner_fill="#FEF2F2",
                    banner_stroke="#FCA5A5",
                    title_fill="#991B1B",
                    svg_body=top_body,
                    tx=3.35,
                    ty=9.0,
                )
            )
        with open(bot_svg, "w", encoding="utf-8") as f:
            f.write(
                build_single_panel_svg(
                    title="2. BOTTOM SIDE (MIRRORED) — BLUE WIRES ONLY (B.Cu)",
                    banner_fill="#EFF6FF",
                    banner_stroke="#93C5FD",
                    title_fill="#1E3A8A",
                    svg_body=bot_body,
                    tx=18.65,
                    ty=9.0,
                )
            )
        with open(sbs_svg, "w", encoding="utf-8") as f:
            f.write(build_side_by_side_svg(top_body=top_body, bot_body=bot_body))

        top_png = os.path.join(HW_DIR, "dona-perfboard-3x7-top.png")
        bot_png = os.path.join(HW_DIR, "dona-perfboard-3x7-bottom.png")
        sbs_png = os.path.join(HW_DIR, "dona-perfboard-3x7-side-by-side.png")
        default_png = os.path.join(HW_DIR, "dona-perfboard-3x7.png")

        tw, th = render_svg_to_png(top_svg, top_png, view_w=92.0, view_h=52.0, size=2400)
        bw, bh = render_svg_to_png(bot_svg, bot_png, view_w=92.0, view_h=52.0, size=2400)
        sw, sh = render_svg_to_png(sbs_svg, sbs_png, view_w=188.0, view_h=55.0, size=3400)
        shutil.copyfile(sbs_png, default_png)

        print(f"Wrote {top_png} ({tw}x{th})")
        print(f"Wrote {bot_png} ({bw}x{bh})")
        print(f"Wrote {sbs_png} ({sw}x{sh})")
        print(f"Copied {default_png}")
        print(f"Wrote {pdf_out}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        for stale in glob.glob("/tmp/perf-*"):
            try:
                os.remove(stale)
            except OSError:
                pass


if __name__ == "__main__":
    main()
