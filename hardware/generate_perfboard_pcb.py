#!/usr/bin/env python3
"""
Generate a DRC-clean KiCad 10 PCB layout for a standard 3x7 cm (70 x 30 mm)
24x10 hole (2.54 mm pitch) perfboard matching hardware/dona-wiring.kicad_sch.

All modules plug into straight female 2.54 mm headers (no discrete resistors or
external capacitors; 100% on-grid solder paths, 0 vias, only 2 top jumpers):
  - U1: Arduino Nano v3.x (cols 2..16, rows B & H, USB port at LEFT edge)
  - J1: HLK-LD2410C mmWave Radar 5-pin upright header (col 19, rows C..G)
        Pins bottom->top: 1:VCC(5V)=G19, 2:GND=F19, 3:OUT=E19, 4:RX(NC)=D19, 5:TX(NC)=C19
  - J3: External-5V LED 2-pin output header (col 21, A21=DIN, B21=Common GND)
  - J2: BME680 6-pin upright header (col 23, rows B..G)
        Pins top->bottom: 1:VCC(3.3V)=B23, 2:GND=C23, 3:SCL=D23, 4:SDA=E23, 5:SDO(GND)=F23, 6:CS(3.3V)=G23
"""

from __future__ import annotations

import math
import os
import re
import uuid

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
FP_DIR = "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints"

BOARD_W = 70.0
BOARD_H = 30.0
PITCH = 2.54
COLS = 24
ROWS = 10
ROW_LETTERS = "ABCDEFGHIJ"

# Centered 24x10 grid inside 70 x 30 mm:
GRID_X0 = 5.79
GRID_Y0 = 3.57

NETS = [
    (0, ""),
    (1, "GND"),
    (2, "+5V"),
    (3, "+3V3"),
    (4, "RADAR_OUT"),
    (5, "LED_DIN"),
    (6, "I2C_SDA"),
    (7, "I2C_SCL"),
]
NET_BY_NAME = {name: nid for nid, name in NETS}


def uid() -> str:
    return str(uuid.uuid4())


def grid_xy(col: int, row: str | int) -> tuple[float, float]:
    """Return board (x, y) in mm for 1-based col (1..24) and row ('A'..'J' or 0..9)."""
    r_idx = ROW_LETTERS.index(row.upper()) if isinstance(row, str) else int(row)
    if not (1 <= col <= COLS and 0 <= r_idx < ROWS):
        raise ValueError(f"Out of 24x10 perfboard grid: col={col}, row={row}")
    return (round(GRID_X0 + (col - 1) * PITCH, 4), round(GRID_Y0 + r_idx * PITCH, 4))


def rotate_pcb_local(x: float, y: float, rot_deg: float) -> tuple[float, float]:
    """Transform footprint-local (x, y) into board offsets for KiCad CCW angle rot_deg."""
    rad = math.radians(rot_deg)
    c = math.cos(rad)
    s = math.sin(rad)
    return (x * c + y * s, -x * s + y * c)


def parse_top_sexpr_items(body: str) -> list[str]:
    items: list[str] = []
    i = 0
    n = len(body)
    while i < n:
        if body[i] == "(":
            depth = 0
            start = i
            in_str = False
            esc = False
            while i < n:
                ch = body[i]
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = not in_str
                elif not in_str:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            items.append(body[start : i + 1])
                            break
                i += 1
        i += 1
    return items


class PerfboardPCBBuilder:
    def __init__(self) -> None:
        self.elements: list[str] = []

    def add_footprint(
        self,
        lib_pretty: str,
        fp_name: str,
        ref: str,
        value: str,
        x: float,
        y: float,
        rot: float = 0.0,
        pad_nets: dict[str, str] | None = None,
        ref_at: tuple[float, float, float] | None = None,
        val_at: tuple[float, float, float] | None = None,
        hide_val: bool = False,
        hide_ref: bool = False,
    ) -> dict[str, tuple[float, float]]:
        path = os.path.join(FP_DIR, f"{lib_pretty}.pretty", f"{fp_name}.kicad_mod")
        raw = open(path, encoding="utf-8").read().strip()
        inner = raw[raw.find("\n") + 1 : raw.rfind(")")]
        items = parse_top_sexpr_items(inner)
        pad_nets = pad_nets or {}

        out_lines = [
            f'\t(footprint "{lib_pretty}:{fp_name}"',
            '\t\t(layer "F.Cu")',
            f'\t\t(uuid "{uid()}")',
            f'\t\t(at {round(x, 4)} {round(y, 4)} {rot})',
        ]

        placed_pads: dict[str, tuple[float, float]] = {}

        for it in items:
            if it.startswith("(version ") or it.startswith("(generator ") or it.startswith("(generator_version ") or it.startswith("(layer ") or it.startswith("(embedded_fonts "):
                continue

            if it.startswith('(property "Reference"'):
                rx, ry, rrot = ref_at if ref_at is not None else (0.0, -2.38, 0.0)
                hide_line = "\n\t\t\t(hide yes)" if hide_ref else ""
                out_lines.append(
                    f"""\t\t(property "Reference" "{ref}"
\t\t\t(at {round(rx, 4)} {round(ry, 4)} {rrot})
\t\t\t(layer "F.SilkS"){hide_line}
\t\t\t(uuid "{uid()}")
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1 1)
\t\t\t\t\t(thickness 0.15)
\t\t\t\t)
\t\t\t)
\t\t)"""
                )
                continue

            if it.startswith('(property "Value"'):
                vx, vy, vrot = val_at if val_at is not None else (0.0, 2.38, 0.0)
                hide_line = "\n\t\t\t(hide yes)" if hide_val else ""
                out_lines.append(
                    f"""\t\t(property "Value" "{value}"
\t\t\t(at {round(vx, 4)} {round(vy, 4)} {vrot})
\t\t\t(layer "F.Fab"){hide_line}
\t\t\t(uuid "{uid()}")
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1 1)
\t\t\t\t\t(thickness 0.15)
\t\t\t\t)
\t\t\t)
\t\t)"""
                )
                continue

            if it.startswith("(pad "):
                m_pad = re.match(r'^\(pad\s+"([^"]*)"', it)
                m_at = re.search(r'\(at\s+([\d.\-]+)\s+([\d.\-]+)(?:\s+([\d.\-]+))?\)', it)
                pnum = m_pad.group(1) if m_pad else ""
                if m_at:
                    lx, ly = float(m_at.group(1)), float(m_at.group(2))
                    dx, dy = rotate_pcb_local(lx, ly, rot)
                    wx, wy = round(x + dx, 4), round(y + dy, 4)
                    if pnum:
                        placed_pads[pnum] = (wx, wy)

                blk = it
                net_name = pad_nets.get(pnum)
                if net_name:
                    nid = NET_BY_NAME[net_name]
                    if "(net " not in blk:
                        blk = blk[:-1].rstrip() + f'\n\t\t(net {nid} "{net_name}")\n\t)'
                if "(uuid " not in blk:
                    blk = blk[:-1].rstrip() + f'\n\t\t(uuid "{uid()}")\n\t)'
                for ln in blk.splitlines():
                    out_lines.append("\t\t" + ln.lstrip("\t") if ln.startswith("\t") else "\t\t" + ln)
                continue

            if it.startswith("(fp_"):
                blk = it
                if "(uuid " not in blk:
                    blk = blk[:-1].rstrip() + f'\n\t\t(uuid "{uid()}")\n\t)'
                for ln in blk.splitlines():
                    out_lines.append("\t\t" + ln.lstrip("\t") if ln.startswith("\t") else "\t\t" + ln)
                continue

            for ln in it.splitlines():
                out_lines.append("\t\t" + ln.lstrip("\t") if ln.startswith("\t") else "\t\t" + ln)

        out_lines.append("\t)")
        self.elements.append("\n".join(out_lines))
        return placed_pads

    def add_rect(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        layer: str,
        width: float = 0.15,
        stroke_type: str = "solid",
    ) -> None:
        self.elements.append(
            f"""\t(gr_rect
\t\t(start {round(x1, 4)} {round(y1, 4)})
\t\t(end {round(x2, 4)} {round(y2, 4)})
\t\t(stroke
\t\t\t(width {width})
\t\t\t(type {stroke_type})
\t\t)
\t\t(fill none)
\t\t(layer "{layer}")
\t\t(uuid "{uid()}")
\t)"""
        )

    def add_circle(self, cx: float, cy: float, radius: float, layer: str, width: float = 0.08) -> None:
        self.elements.append(
            f"""\t(gr_circle
\t\t(center {round(cx, 4)} {round(cy, 4)})
\t\t(end {round(cx + radius, 4)} {round(cy, 4)})
\t\t(stroke
\t\t\t(width {width})
\t\t\t(type solid)
\t\t)
\t\t(fill none)
\t\t(layer "{layer}")
\t\t(uuid "{uid()}")
\t)"""
        )

    def add_text(
        self,
        text: str,
        x: float,
        y: float,
        layer: str = "F.SilkS",
        size: float = 0.85,
        thickness: float = 0.14,
        rot: float = 0.0,
        justify: str = "",
        mirror: bool = False,
    ) -> None:
        safe = text.replace('"', '\\"').replace("\n", "\\n")
        just_parts = []
        if justify:
            just_parts.append(justify)
        if mirror:
            just_parts.append("mirror")
        just_str = f"\n\t\t\t(justify {' '.join(just_parts)})" if just_parts else ""
        self.elements.append(
            f"""\t(gr_text "{safe}"
\t\t(at {round(x, 4)} {round(y, 4)} {rot})
\t\t(layer "{layer}")
\t\t(uuid "{uid()}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size {size} {size})
\t\t\t\t(thickness {thickness})
\t\t\t){just_str}
\t\t)
\t)"""
        )

    def add_segment(self, x1: float, y1: float, x2: float, y2: float, layer: str, net_name: str, width: float = 0.5) -> None:
        x1, y1, x2, y2 = round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)
        if x1 == x2 and y1 == y2:
            return
        nid = NET_BY_NAME[net_name]
        self.elements.append(
            f"""\t(segment
\t\t(start {x1} {y1})
\t\t(end {x2} {y2})
\t\t(width {width})
\t\t(layer "{layer}")
\t\t(net {nid})
\t\t(uuid "{uid()}")
\t)"""
        )

    def add_route(self, pts: list[tuple[float, float]], layer: str, net_name: str, width: float = 0.5) -> None:
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            self.add_segment(x1, y1, x2, y2, layer=layer, net_name=net_name, width=width)

    def build(self) -> str:
        # 1. Board outline (3x7 cm = 70 x 30 mm) and 24x10 perfboard hole guides
        self.add_rect(0.0, 0.0, BOARD_W, BOARD_H, layer="Edge.Cuts", width=0.15)
        for r in range(ROWS):
            _, ry = grid_xy(1, r)
            self.add_text(ROW_LETTERS[r], 3.8, ry, layer="Cmts.User", size=0.8, thickness=0.13)
            self.add_text(ROW_LETTERS[r], BOARD_W - 3.8, ry, layer="Cmts.User", size=0.8, thickness=0.13)
            # Mirrored bottom labels so the flipped solder-side PNG reads forward
            self.add_text(ROW_LETTERS[r], 3.8, ry, layer="B.Fab", size=0.8, thickness=0.13, mirror=True)
            self.add_text(ROW_LETTERS[r], BOARD_W - 3.8, ry, layer="B.Fab", size=0.8, thickness=0.13, mirror=True)
            for c in range(1, COLS + 1):
                cx, cy = grid_xy(c, r)
                self.add_circle(cx, cy, 0.45, layer="Dwgs.User", width=0.06)
        for c in range(1, COLS + 1):
            cx, _ = grid_xy(c, 0)
            self.add_text(str(c), cx, 1.35, layer="Cmts.User", size=0.72, thickness=0.12)
            self.add_text(str(c), cx, 1.35, layer="B.Fab", size=0.72, thickness=0.12, mirror=True)

        # 4 Corner M2 mounting holes
        for idx, (mx, my) in enumerate([(2.0, 2.0), (68.0, 2.0), (2.0, 28.0), (68.0, 28.0)], start=1):
            self.add_footprint(
                "MountingHole",
                "MountingHole_2.2mm_M2",
                f"H{idx}",
                "M2",
                mx,
                my,
                hide_ref=True,
                hide_val=True,
            )

        # 2. Place ONLY the 4 straight female header footprints on exact 2.54 mm holes
        # U1: Arduino Nano v3.x (rot=270: Pin 1 TX=B16, Pin 15 D12=B2, Pin 16 D13=H2, Pin 30 VIN=H16)
        u1_x, u1_y = grid_xy(16, "B")
        u1_pads = self.add_footprint(
            "Module",
            "Arduino_Nano",
            "U1",
            "Arduino_Nano_v3",
            u1_x,
            u1_y,
            rot=270.0,
            pad_nets={
                "4": "GND",
                "5": "RADAR_OUT",
                "9": "LED_DIN",
                "17": "+3V3",
                "23": "I2C_SDA",
                "24": "I2C_SCL",
                "27": "+5V",
                "29": "GND",
            },
            ref_at=(17.78, -7.62, 90.0),
            val_at=(17.78, 7.62, 90.0),
            hide_val=True,
        )
        assert u1_pads["1"] == grid_xy(16, "B")
        assert u1_pads["15"] == grid_xy(2, "B")
        assert u1_pads["16"] == grid_xy(2, "H")
        assert u1_pads["30"] == grid_xy(16, "H")

        # J1: HLK-LD2410C 5-pin upright female header (col 19, rot=180 at G19 -> G19=5V..C19=TX)
        j1_x, j1_y = grid_xy(19, "G")
        j1_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x05_P2.54mm_Vertical",
            "J1",
            "HLK-LD2410C",
            j1_x,
            j1_y,
            rot=180.0,
            pad_nets={
                "1": "+5V",
                "2": "GND",
                "3": "RADAR_OUT",
            },
            ref_at=(0.0, -2.5, 0.0),
            val_at=(0.0, 12.5, 0.0),
            hide_val=True,
        )
        assert j1_pads["1"] == grid_xy(19, "G")
        assert j1_pads["3"] == grid_xy(19, "E")
        assert j1_pads["5"] == grid_xy(19, "C")

        # Upright 22 mm x 4 mm HLK-LD2410C module clearance outline (centered on col 19, C..G)
        self.add_rect(j1_x - 2.0, 2.75, j1_x + 2.0, 24.75, layer="Dwgs.User", width=0.1, stroke_type="dash")

        # J3: External-5V LED 2-pin header (col 21: A21=LED_DIN, B21=Common GND)
        j3_x, j3_y = grid_xy(21, "A")
        j3_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x02_P2.54mm_Vertical",
            "J3",
            "LED_OUT_2PIN",
            j3_x,
            j3_y,
            rot=0.0,
            pad_nets={"1": "LED_DIN", "2": "GND"},
            ref_at=(0.0, 5.2, 0.0),
            val_at=(0.0, -2.2, 0.0),
            hide_val=True,
        )
        assert j3_pads["1"] == grid_xy(21, "A")
        assert j3_pads["2"] == grid_xy(21, "B")

        # J2: BME680 6-pin upright female header (col 23, rows B..G)
        # B23=1:VCC(3.3V), C23=2:GND, D23=3:SCL, E23=4:SDA, F23=5:SDO(GND), G23=6:CS(3.3V)
        j2_x, j2_y = grid_xy(23, "B")
        j2_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x06_P2.54mm_Vertical",
            "J2",
            "BME680_6PIN",
            j2_x,
            j2_y,
            rot=0.0,
            pad_nets={
                "1": "+3V3",
                "2": "GND",
                "3": "I2C_SCL",
                "4": "I2C_SDA",
                "5": "GND",
                "6": "+3V3",
            },
            ref_at=(0.0, -2.38, 0.0),
            val_at=(0.0, 15.0, 0.0),
            hide_val=True,
        )
        assert j2_pads["1"] == grid_xy(23, "B")
        assert j2_pads["6"] == grid_xy(23, "G")

        # Upright ~16 mm x 4 mm purple BME680 module clearance outline (centered on col 23, B..G)
        self.add_rect(j2_x - 1.9, j2_pads["1"][1] - 1.65, j2_x + 1.9, j2_pads["6"][1] + 1.65, layer="Dwgs.User", width=0.1, stroke_type="dash")

        # 3. 100% On-Grid Routing (0 vias; 5 bottom solder paths + 2 top insulated jumpers)
        # 3a. LED_DIN (B.Cu): U1.D6 (B8) -> A8 -> A21 (J3.1)
        self.add_route(
            [u1_pads["9"], grid_xy(8, "A"), j3_pads["1"]],
            layer="B.Cu",
            net_name="LED_DIN",
            width=0.5,
        )

        # 3b. RADAR_OUT (B.Cu): U1.D2 (B12) -> E12 -> E19 (J1.3)
        self.add_route(
            [u1_pads["5"], grid_xy(12, "E"), j1_pads["3"]],
            layer="B.Cu",
            net_name="RADAR_OUT",
            width=0.5,
        )

        # 3c. +5V (B.Cu): U1.27 (H13) -> G13 -> G19 (J1.1)
        self.add_route(
            [u1_pads["27"], grid_xy(13, "G"), j1_pads["1"]],
            layer="B.Cu",
            net_name="+5V",
            width=0.6,
        )

        # 3d. +3V3 (B.Cu, 100% on real grid holes H3 -> J3 -> J24 -> B24 -> B23 & G24 -> G23):
        self.add_route(
            [
                u1_pads["17"],
                grid_xy(3, "J"),
                grid_xy(24, "J"),
                grid_xy(24, "B"),
                j2_pads["1"],
            ],
            layer="B.Cu",
            net_name="+3V3",
            width=0.6,
        )
        self.add_route(
            [grid_xy(24, "G"), j2_pads["6"]],
            layer="B.Cu",
            net_name="+3V3",
            width=0.6,
        )

        # 3e. GND (B.Cu, connects both Nano GND pins + J1.2 + J3.2 + J2.2 + J2.5 SDO):
        # Top GND bus: U1.4 (B13) -> C13 -> C18 -> B18 -> B21 (J3.2) -> B22 -> C22 -> C23 (J2.2)
        self.add_route(
            [
                u1_pads["4"],
                grid_xy(13, "C"),
                grid_xy(18, "C"),
                grid_xy(18, "B"),
                j3_pads["2"],
                grid_xy(22, "B"),
                grid_xy(22, "C"),
                j2_pads["2"],
            ],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )
        # Drop GND from J3.2 (B21) down Col 21 to F21 -> F19 (J1.2 Radar GND) & F23 (J2.5 SDO):
        self.add_route(
            [j3_pads["2"], grid_xy(21, "F"), j1_pads["2"]],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )
        self.add_route(
            [grid_xy(21, "F"), j2_pads["5"]],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )
        # Bottom Nano GND: U1.29 (H15) -> I15 -> I21 -> F21
        self.add_route(
            [u1_pads["29"], grid_xy(15, "I"), grid_xy(21, "I"), grid_xy(21, "F")],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )

        # 3f. ONLY 2 TOP INSULATED JUMPERS (F.Cu, 0 vias, non-crossing):
        # Jumper 1 - I2C_SCL: U1.A5 (H10) -> D10 -> D17 -> B17 -> B20 -> D20 -> D23 (J2.3 SCL)
        self.add_route(
            [
                u1_pads["24"],
                grid_xy(10, "D"),
                grid_xy(17, "D"),
                grid_xy(17, "B"),
                grid_xy(20, "B"),
                grid_xy(20, "D"),
                j2_pads["3"],
            ],
            layer="F.Cu",
            net_name="I2C_SCL",
            width=0.45,
        )
        # Jumper 2 - I2C_SDA: U1.A4 (H9) -> I9 -> I22 -> E22 -> E23 (J2.4 SDA)
        self.add_route(
            [
                u1_pads["23"],
                grid_xy(9, "I"),
                grid_xy(22, "I"),
                grid_xy(22, "E"),
                j2_pads["4"],
            ],
            layer="F.Cu",
            net_name="I2C_SDA",
            width=0.45,
        )

        # 4. Crisp PCB Assembly & Pin Labels (Cmts.User, 0 text overlaps)
        self.add_text("DONA 3x7 PERFBOARD v2.1 | BLUE=Bottom Solder | RED=2 Top Jumpers (SCL/SDA)", 35.0, 28.75, layer="Cmts.User", size=0.82, thickness=0.14)
        self.add_text("USB", 4.6, 13.7, layer="Cmts.User", size=0.8)
        self.add_text("D6", *self._offset_xy(u1_pads["9"], 0.0, 1.8), layer="Cmts.User", size=0.7)
        self.add_text("D2", *self._offset_xy(u1_pads["5"], 0.0, 1.8), layer="Cmts.User", size=0.7)
        self.add_text("GND", *self._offset_xy(u1_pads["4"], 0.0, 1.8), layer="Cmts.User", size=0.6)
        self.add_text("3V3", *self._offset_xy(u1_pads["17"], 0.0, -1.8), layer="Cmts.User", size=0.7)
        self.add_text("A4", *self._offset_xy(u1_pads["23"], 0.0, -1.8), layer="Cmts.User", size=0.7)
        self.add_text("A5", *self._offset_xy(u1_pads["24"], 0.0, -1.8), layer="Cmts.User", size=0.7)
        self.add_text("5V", *self._offset_xy(u1_pads["27"], 0.0, -1.8), layer="Cmts.User", size=0.7)
        self.add_text("GND", *self._offset_xy(u1_pads["29"], 0.0, -1.8), layer="Cmts.User", size=0.6)

        # Radar J1 labels (left of col 19, clear of J1 silkscreen)
        self.add_text("TX", *self._offset_xy(j1_pads["5"], -2.6, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("RX", *self._offset_xy(j1_pads["4"], -2.6, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("OUT", *self._offset_xy(j1_pads["3"], -2.7, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("GND", *self._offset_xy(j1_pads["2"], -2.7, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("5V", *self._offset_xy(j1_pads["1"], -2.6, 0.0), layer="Cmts.User", size=0.62)

        # LED J3 labels (left of col 21, clear of J1/J2)
        self.add_text("DIN", *self._offset_xy(j3_pads["1"], -2.4, 0.0), layer="Cmts.User", size=0.65)
        self.add_text("GND", *self._offset_xy(j3_pads["2"], -2.4, 0.0), layer="Cmts.User", size=0.65)

        # BME680 J2 labels (right of col 23, over col 24/25)
        self.add_text("VCC", *self._offset_xy(j2_pads["1"], 2.6, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("GND", *self._offset_xy(j2_pads["2"], 2.6, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("SCL", *self._offset_xy(j2_pads["3"], 2.5, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("SDA", *self._offset_xy(j2_pads["4"], 2.5, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("SDO", *self._offset_xy(j2_pads["5"], 2.6, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("CS", *self._offset_xy(j2_pads["6"], 2.4, 0.0), layer="Cmts.User", size=0.62)

        self.add_text(
            "BOTTOM SOLDER SIDE (B.Cu = Solder Bridges | 0 Vias | 100% On-Grid Holes)",
            35.0,
            28.75,
            layer="B.Fab",
            size=0.8,
            thickness=0.13,
            mirror=True,
        )

        net_lines = "\n".join(f'\t(net {nid} "{name}")' for nid, name in NETS)
        body = "\n".join(self.elements)
        return f"""(kicad_pcb
\t(version 20241229)
\t(generator "pcbnew")
\t(generator_version "10.0")
\t(general
\t\t(thickness 1.6)
\t\t(legacy_teardrops no)
\t)
\t(paper "A4")
\t(title_block
\t\t(title "Dona Care Station - 3x7 cm Perfboard Layout")
\t\t(date "2026-12-12")
\t\t(rev "v2.1")
\t\t(company "Dona Smart Home Assistant")
\t\t(comment 1 "24x10 Holes @ 2.54 mm Pitch (70 x 30 mm) — Straight Female Headers")
\t\t(comment 2 "BME680 6-Pin (3.3V) + HLK-LD2410C (5V) + External-5V LED (2-Pin)")
\t)
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal)
\t\t(9 "F.Adhes" user "F.Adhesive")
\t\t(11 "B.Adhes" user "B.Adhesive")
\t\t(13 "F.Paste" user)
\t\t(15 "B.Paste" user)
\t\t(5 "F.SilkS" user "F.Silkscreen")
\t\t(7 "B.SilkS" user "F.Silkscreen")
\t\t(1 "F.Mask" user)
\t\t(3 "B.Mask" user)
\t\t(17 "Dwgs.User" user "User.Drawings")
\t\t(19 "Cmts.User" user "User.Comments")
\t\t(21 "Eco1.User" user "User.Eco1")
\t\t(23 "Eco2.User" user "User.Eco2")
\t\t(25 "Edge.Cuts" user)
\t\t(27 "Margin" user)
\t\t(31 "F.CrtYd" user "F.Courtyard")
\t\t(29 "B.CrtYd" user "B.Courtyard")
\t\t(35 "F.Fab" user)
\t\t(33 "B.Fab" user)
\t)
\t(setup
\t\t(pad_to_mask_clearance 0)
\t\t(allow_soldermask_bridges_in_footprints no)
\t\t(tenting front back)
\t\t(aux_axis_origin 0 0)
\t\t(grid_origin {GRID_X0} {GRID_Y0})
\t\t(pcbplotparams
\t\t\t(layerselection 0x00000000_00000000_00000000_000000a5)
\t\t\t(plot_on_all_layers_selection 0x00000000_00000000_00000000_00000000)
\t\t\t(disableapertmacros no)
\t\t\t(usegerberextensions no)
\t\t\t(usegerberattributes yes)
\t\t\t(usegerberadvancedattributes yes)
\t\t\t(creategerberjobfile yes)
\t\t\t(dashed_line_dash_ratio 12.000000)
\t\t\t(dashed_line_gap_ratio 3.000000)
\t\t\t(svgprecision 4)
\t\t\t(plotframeref no)
\t\t\t(mode 1)
\t\t\t(useauxorigin no)
\t\t\t(hpglpennumber 1)
\t\t\t(hpglpenspeed 20)
\t\t\t(hpglpendiameter 15.000000)
\t\t\t(pdf_front_fp_property_popups yes)
\t\t\t(pdf_back_fp_property_popups yes)
\t\t\t(pdf_metadata yes)
\t\t\t(pdf_single_document no)
\t\t\t(dxfprecision 2)
\t\t\t(dxfunits 0)
\t\t\t(dxfusepcbnewfont no)
\t\t\t(psnegative no)
\t\t\t(psa4output no)
\t\t\t(plotreference yes)
\t\t\t(plotvalue yes)
\t\t\t(plotfptext yes)
\t\t\t(plotinvisibletext no)
\t\t\t(sketchpadsonfab no)
\t\t\t(plotpadnumbers no)
\t\t\t(hidednponfab no)
\t\t\t(sketchdnponfab yes)
\t\t\t(crossoutdnponfab yes)
\t\t\t(subtractmaskfromsilk no)
\t\t\t(outputformat 1)
\t\t\t(mirror no)
\t\t\t(drillshape 1)
\t\t\t(scaleselection 1)
\t\t\t(outputdirectory "")
\t\t)
\t)
{net_lines}
{body}
\t(embedded_fonts no)
)
"""

    @staticmethod
    def _offset_xy(xy: tuple[float, float], dx: float, dy: float) -> tuple[float, float]:
        return (round(xy[0] + dx, 4), round(xy[1] + dy, 4))


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    builder = PerfboardPCBBuilder()
    pcb_text = builder.build()
    pcb_path = os.path.join(OUT_DIR, "dona-wiring.kicad_pcb")
    with open(pcb_path, "w", encoding="utf-8") as f:
        f.write(pcb_text)
    print("Wrote:", pcb_path)


if __name__ == "__main__":
    main()
