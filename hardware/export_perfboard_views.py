#!/usr/bin/env python3
"""
Export separate Top (F.Cu Red) and Bottom (B.Cu Blue, Mirrored) SVG/PNG/PDF views
and compose side-by-side PNG diagrams from the 3x7 cm and 4x6 cm KiCad PCBs
without any overlapping red/blue traces.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass

HW_DIR = os.path.dirname(os.path.abspath(__file__))
KICAD_CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"

TOP_LAYERS = "F.Cu,F.SilkS,F.Fab,Edge.Cuts,Dwgs.User,Cmts.User"
BOT_LAYERS = "B.Cu,B.Fab,Edge.Cuts,Dwgs.User"


@dataclass(frozen=True)
class BoardViewSpec:
    prefix: str
    pcb_filename: str
    footer_label: str
    panel_w: float
    panel_h: float
    top_tx: float
    bot_tx: float
    board_ty: float
    sbs_w: float
    sbs_h: float
    sbs_bot_tx: float


BOARD_SPECS: tuple[BoardViewSpec, ...] = (
    BoardViewSpec(
        prefix="dona-perfboard-3x7",
        pcb_filename="dona-wiring.kicad_pcb",
        footer_label="Option 1 All-Flat 3x7 cm (24x10) Perfboard  •  RED = Top Side (F.Cu)  •  BLUE = Bottom Solder Side Mirrored (B.Cu)  •  0 Vias / 0 Split Signals",
        panel_w=92.0,
        panel_h=52.0,
        top_tx=3.35,
        bot_tx=18.65,
        board_ty=9.0,
        sbs_w=188.0,
        sbs_h=55.0,
        sbs_bot_tx=114.65,
    ),
    BoardViewSpec(
        prefix="dona-perfboard-4x6",
        pcb_filename="dona-perfboard-4x6.kicad_pcb",
        footer_label="Option 1 All-Flat 4x6 cm (20x14) Perfboard  •  RED = Top Side (F.Cu)  •  BLUE = Bottom Solder Side Mirrored (B.Cu)  •  0 Vias / 0 Split Signals",
        panel_w=82.0,
        panel_h=62.0,
        top_tx=3.4,
        bot_tx=18.6,
        board_ty=9.0,
        sbs_w=168.0,
        sbs_h=65.0,
        sbs_bot_tx=104.6,
    ),
)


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
    panel_w: float,
    panel_h: float,
    tx: float,
    ty: float,
) -> str:
    """Wrap a single KiCad SVG layer export into a clean white-backed SVG."""
    banner_w = panel_w - 4.0
    mid_x = panel_w / 2.0
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" version="1.1"
     width="{panel_w}mm" height="{panel_h}mm" viewBox="0 0 {panel_w} {panel_h}">
  <rect x="0" y="0" width="{panel_w}" height="{panel_h}" fill="#FFFFFF"/>
  <rect x="2" y="1.5" width="{banner_w}" height="5.8" rx="1.1"
        fill="{banner_fill}" stroke="{banner_stroke}" stroke-width="0.25"/>
  <text x="{mid_x}" y="5.25" text-anchor="middle"
        font-family="Helvetica Neue, Arial, sans-serif" font-size="2.35"
        font-weight="700" fill="{title_fill}">{title}</text>
  <g transform="translate({tx}, {ty})">
{svg_body}
  </g>
</svg>
"""


def build_side_by_side_svg(spec: BoardViewSpec, top_body: str, bot_body: str) -> str:
    """Compose Top (Red) on Left and Bottom Mirrored (Blue) on Right."""
    half_w = spec.sbs_w / 2.0
    hdr_w = half_w - 6.0
    left_mid = 2.0 + hdr_w / 2.0
    right_x = half_w + 4.0
    right_mid = right_x + hdr_w / 2.0
    div_bot = spec.sbs_h - 5.2
    footer_y = spec.sbs_h - 2.4
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" version="1.1"
     width="{spec.sbs_w}mm" height="{spec.sbs_h}mm" viewBox="0 0 {spec.sbs_w} {spec.sbs_h}">
  <rect x="0" y="0" width="{spec.sbs_w}" height="{spec.sbs_h}" fill="#FFFFFF"/>

  <!-- Left Panel Header: Top Side (Red F.Cu) -->
  <rect x="2" y="1.5" width="{hdr_w}" height="6.0" rx="1.2"
        fill="#FEF2F2" stroke="#FCA5A5" stroke-width="0.25"/>
  <text x="{left_mid}" y="5.35" text-anchor="middle"
        font-family="Helvetica Neue, Arial, sans-serif" font-size="2.35"
        font-weight="700" fill="#991B1B">1. TOP SIDE — RED WIRES ONLY (F.Cu)</text>

  <!-- Vertical Center Divider -->
  <line x1="{half_w}" y1="1.8" x2="{half_w}" y2="{div_bot}"
        stroke="#CBD5E1" stroke-width="0.35" stroke-dasharray="1.2,1.0"/>

  <!-- Right Panel Header: Bottom Side Mirrored (Blue B.Cu) -->
  <rect x="{right_x}" y="1.5" width="{hdr_w}" height="6.0" rx="1.2"
        fill="#EFF6FF" stroke="#93C5FD" stroke-width="0.25"/>
  <text x="{right_mid}" y="5.35" text-anchor="middle"
        font-family="Helvetica Neue, Arial, sans-serif" font-size="2.25"
        font-weight="700" fill="#1E3A8A">2. BOTTOM SIDE (MIRRORED) — BLUE WIRES ONLY (B.Cu)</text>

  <!-- Left Panel Board (Top F.Cu) -->
  <g transform="translate({spec.top_tx}, {spec.board_ty})">
{top_body}
  </g>

  <!-- Right Panel Board (Bottom B.Cu Mirrored) -->
  <g transform="translate({spec.sbs_bot_tx}, {spec.board_ty})">
{bot_body}
  </g>

  <!-- Footer Legend -->
  <text x="{half_w}" y="{footer_y}" text-anchor="middle"
        font-family="Helvetica Neue, Arial, sans-serif" font-size="1.85"
        font-weight="500" fill="#475569">{spec.footer_label}</text>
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


def export_board(spec: BoardViewSpec, tmp_dir: str) -> None:
    """Export top, bottom (mirrored), side-by-side PNGs, and multipage PDF for one board."""
    pcb_path = os.path.join(HW_DIR, spec.pcb_filename)
    if not os.path.exists(pcb_path):
        print(f"Skipping missing PCB: {pcb_path}")
        return

    top_raw = os.path.join(tmp_dir, f"{spec.prefix}-top-raw.svg")
    bot_raw = os.path.join(tmp_dir, f"{spec.prefix}-bot-raw.svg")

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
            pcb_path,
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
            pcb_path,
        ],
        check=True,
    )

    pdf_out = os.path.join(HW_DIR, f"{spec.prefix}.pdf")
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
            pcb_path,
        ],
        check=True,
    )

    top_body = extract_svg_body(top_raw)
    bot_body = extract_svg_body(bot_raw)

    top_svg = os.path.join(tmp_dir, f"{spec.prefix}-top.svg")
    bot_svg = os.path.join(tmp_dir, f"{spec.prefix}-bot.svg")
    sbs_svg = os.path.join(tmp_dir, f"{spec.prefix}-sbs.svg")

    with open(top_svg, "w", encoding="utf-8") as f:
        f.write(
            build_single_panel_svg(
                title="1. TOP SIDE — RED WIRES ONLY (F.Cu)",
                banner_fill="#FEF2F2",
                banner_stroke="#FCA5A5",
                title_fill="#991B1B",
                svg_body=top_body,
                panel_w=spec.panel_w,
                panel_h=spec.panel_h,
                tx=spec.top_tx,
                ty=spec.board_ty,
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
                panel_w=spec.panel_w,
                panel_h=spec.panel_h,
                tx=spec.bot_tx,
                ty=spec.board_ty,
            )
        )
    with open(sbs_svg, "w", encoding="utf-8") as f:
        f.write(build_side_by_side_svg(spec, top_body=top_body, bot_body=bot_body))

    top_png = os.path.join(HW_DIR, f"{spec.prefix}-top.png")
    bot_png = os.path.join(HW_DIR, f"{spec.prefix}-bottom.png")
    sbs_png = os.path.join(HW_DIR, f"{spec.prefix}-side-by-side.png")
    default_png = os.path.join(HW_DIR, f"{spec.prefix}.png")

    tw, th = render_svg_to_png(top_svg, top_png, view_w=spec.panel_w, view_h=spec.panel_h, size=2400)
    bw, bh = render_svg_to_png(bot_svg, bot_png, view_w=spec.panel_w, view_h=spec.panel_h, size=2400)
    sw, sh = render_svg_to_png(sbs_svg, sbs_png, view_w=spec.sbs_w, view_h=spec.sbs_h, size=3400)
    shutil.copyfile(sbs_png, default_png)

    print(f"Wrote {top_png} ({tw}x{th})")
    print(f"Wrote {bot_png} ({bw}x{bh})")
    print(f"Wrote {sbs_png} ({sw}x{sh})")
    print(f"Copied {default_png}")
    print(f"Wrote {pdf_out}")


def main() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="dona_perf_")
    try:
        for spec in BOARD_SPECS:
            export_board(spec, tmp_dir)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        for stale in glob.glob("/tmp/perf-*"):
            try:
                os.remove(stale)
            except OSError:
                pass


if __name__ == "__main__":
    main()
