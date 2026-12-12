#!/usr/bin/env python3
"""
Generate a DRC-clean KiCad 10 PCB layout for a standard 3x7 cm (70 x 30 mm)
24x10 hole (2.54 mm pitch) perfboard — Option 1 (All-Flat, Bare Solid Tinned Copper Wire):
  - All modules mount FLAT on straight female 2.54 mm headers (no vertical modules).
  - Maximum thermal separation (~6.8 cm between HLK-LD2410C and BME680):
      * U1: Arduino Nano v3.x (cols 2..16, rows B & H, USB at LEFT edge)
      * J1: HLK-LD2410C 5-pin flat header at bottom-left edge (J4..J8, extends downward)
      * J3: External-5V LED 2-pin header (B20=DIN, C20=Common GND)
      * J2: BME680 6-pin flat header at far-right edge (C23..H23, extends rightward)
  - 100% on-grid bare solid tinned copper wire routing:
      * 0 crossings on B.Cu (bottom), 0 crossings on F.Cu (top), only 1 pass-through hole (F20).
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

    def add_via(self, x: float, y: float, net_name: str, size: float = 1.1, drill: float = 0.6) -> None:
        nid = NET_BY_NAME[net_name]
        self.elements.append(
            f"""\t(via
\t\t(at {round(x, 4)} {round(y, 4)})
\t\t(size {size})
\t\t(drill {drill})
\t\t(layers "F.Cu" "B.Cu")
\t\t(net {nid})
\t\t(uuid "{uid()}")
\t)"""
        )

    def build(self) -> str:
        # 1. Board outline (3x7 cm = 70 x 30 mm) and 24x10 perfboard hole guides
        self.add_rect(0.0, 0.0, BOARD_W, BOARD_H, layer="Edge.Cuts", width=0.15)
        for r in range(ROWS):
            _, ry = grid_xy(1, r)
            self.add_text(ROW_LETTERS[r], 3.8, ry, layer="Cmts.User", size=0.8, thickness=0.13)
            self.add_text(ROW_LETTERS[r], BOARD_W - 3.8, ry, layer="Cmts.User", size=0.8, thickness=0.13)
            # Mirrored bottom coordinates so the flipped solder-side PNG reads forward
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

        # 2. Place all 4 straight female headers on exact 2.54 mm perfboard holes (Option 1: ALL FLAT)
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

        # J1: HLK-LD2410C 5-pin horizontal header at bottom-left edge (J4..J8, rot=270)
        # Left->Right: J4=5:TX(NC), J5=4:RX(NC), J6=3:OUT, J7=2:GND, J8=1:VCC(+5V)
        j1_x, j1_y = grid_xy(8, "J")
        j1_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x05_P2.54mm_Vertical",
            "J1",
            "HLK-LD2410C",
            j1_x,
            j1_y,
            rot=270.0,
            pad_nets={
                "1": "+5V",
                "2": "GND",
                "3": "RADAR_OUT",
            },
            ref_at=(5.08, -2.5, 0.0),
            val_at=(5.08, 2.5, 0.0),
            hide_ref=True,
            hide_val=True,
        )
        assert j1_pads["1"] == grid_xy(8, "J")
        assert j1_pads["3"] == grid_xy(6, "J")
        assert j1_pads["5"] == grid_xy(4, "J")

        # Flat HLK-LD2410C overhang outline (22 x 16 mm extending below bottom edge)
        hlk_cx = grid_xy(6, "J")[0]
        hlk_cy = grid_xy(6, "J")[1]
        self.add_rect(hlk_cx - 11.0, hlk_cy - 1.8, hlk_cx + 11.0, hlk_cy + 14.2, layer="Dwgs.User", width=0.12, stroke_type="dash")
        self.add_text("HLK-LD2410C (FLAT 22x16mm)", hlk_cx, hlk_cy + 8.0, layer="Cmts.User", size=0.9, thickness=0.15)

        # J3: External-5V LED 2-pin header (B20=DIN, C20=Common GND)
        j3_x, j3_y = grid_xy(20, "B")
        j3_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x02_P2.54mm_Vertical",
            "J3",
            "LED_OUT_2PIN",
            j3_x,
            j3_y,
            rot=0.0,
            pad_nets={"1": "LED_DIN", "2": "GND"},
            ref_at=(0.0, -2.2, 0.0),
            val_at=(0.0, 5.0, 0.0),
            hide_ref=True,
            hide_val=True,
        )
        assert j3_pads["1"] == grid_xy(20, "B")
        assert j3_pads["2"] == grid_xy(20, "C")

        # J2: Purple BME680 6-pin flat header at far-right edge (C23..H23, rot=0)
        # Top->Bottom: C23=1:VCC(3.3V), D23=2:GND, E23=3:SCL, F23=4:SDA, G23=5:SDO(GND), H23=6:CS(3.3V)
        j2_x, j2_y = grid_xy(23, "C")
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
            hide_ref=True,
            hide_val=True,
        )
        assert j2_pads["1"] == grid_xy(23, "C")
        assert j2_pads["6"] == grid_xy(23, "H")

        # Flat Purple BME680 overhang outline (25 x 16 mm extending right into cool open air)
        self.add_rect(j2_x - 1.4, j2_pads["1"][1] - 1.65, j2_x + 23.6, j2_pads["6"][1] + 1.65, layer="Dwgs.User", width=0.12, stroke_type="dash")
        self.add_text("BME680 (FLAT ->)", j2_x + 12.8, (j2_pads["1"][1] + j2_pads["6"][1]) / 2.0, layer="Cmts.User", size=0.95, thickness=0.15)

        # 3. 100% On-Grid Bare Solid Tinned Copper Wire Routing
        #    ZERO crossings on B.Cu, ZERO crossings on F.Cu, only 1 hole pass-thru (F20)!

        # --- BOTTOM SIDE (B.Cu, Blue) ---
        # +3V3: H3 (U1.17) -> J3 -> J1 -> A1 -> A24 -> H24 -> H23 (J2.6 CS) & C24 -> C23 (J2.1 VCC)
        self.add_route(
            [
                u1_pads["17"],
                grid_xy(3, "J"),
                grid_xy(1, "J"),
                grid_xy(1, "A"),
                grid_xy(24, "A"),
                grid_xy(24, "H"),
                j2_pads["6"],
            ],
            layer="B.Cu",
            net_name="+3V3",
            width=0.55,
        )
        self.add_route(
            [grid_xy(24, "C"), j2_pads["1"]],
            layer="B.Cu",
            net_name="+3V3",
            width=0.55,
        )

        # LED_DIN: B8 (U1.9 D6) -> C8 -> C18 -> B18 -> B20 (J3.1)
        self.add_route(
            [
                u1_pads["9"],
                grid_xy(8, "C"),
                grid_xy(18, "C"),
                grid_xy(18, "B"),
                j3_pads["1"],
            ],
            layer="B.Cu",
            net_name="LED_DIN",
            width=0.55,
        )

        # GND (Bottom): J7 (J1.2) -> I7 -> I22 -> C22 -> C20 (J3.2)
        #               & I15 -> H15 (U1.29) & D22 -> D23 (J2.2) & G22 -> G23 (J2.5 SDO)
        self.add_route(
            [
                j1_pads["2"],
                grid_xy(7, "I"),
                grid_xy(22, "I"),
                grid_xy(22, "C"),
                j3_pads["2"],
            ],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )
        self.add_route([grid_xy(15, "I"), u1_pads["29"]], layer="B.Cu", net_name="GND", width=0.6)
        self.add_route([grid_xy(22, "D"), j2_pads["2"]], layer="B.Cu", net_name="GND", width=0.55)
        self.add_route([grid_xy(22, "G"), j2_pads["5"]], layer="B.Cu", net_name="GND", width=0.55)

        # I2C_SDA (Bottom leg): H9 (U1.23 A4) -> F9 -> F20 (pass-through hole!)
        self.add_route(
            [u1_pads["23"], grid_xy(9, "F"), grid_xy(20, "F")],
            layer="B.Cu",
            net_name="I2C_SDA",
            width=0.5,
        )
        # Pass bare copper wire from Bottom -> Top through empty hole F20:
        self.add_via(*grid_xy(20, "F"), net_name="I2C_SDA")

        # --- TOP SIDE (F.Cu, Red bare solid tinned copper wires, 0 crossings) ---
        # RADAR_OUT: B12 (U1.5 D2) -> C12 -> C1 -> I1 -> I6 -> J6 (J1.3 OUT)
        self.add_route(
            [
                u1_pads["5"],
                grid_xy(12, "C"),
                grid_xy(1, "C"),
                grid_xy(1, "I"),
                grid_xy(6, "I"),
                j1_pads["3"],
            ],
            layer="F.Cu",
            net_name="RADAR_OUT",
            width=0.5,
        )

        # +5V: H13 (U1.27 +5V) -> J13 -> J8 (J1.1 VCC)
        self.add_route(
            [u1_pads["27"], grid_xy(13, "J"), j1_pads["1"]],
            layer="F.Cu",
            net_name="+5V",
            width=0.55,
        )

        # GND (Nano top GND bridge): B13 (U1.4 GND) -> C13 -> C20 (J3.2 GND)
        self.add_route(
            [u1_pads["4"], grid_xy(13, "C"), j3_pads["2"]],
            layer="F.Cu",
            net_name="GND",
            width=0.55,
        )

        # I2C_SCL: H10 (U1.24 A5) -> E10 -> E23 (J2.3 SCL)
        self.add_route(
            [u1_pads["24"], grid_xy(10, "E"), j2_pads["3"]],
            layer="F.Cu",
            net_name="I2C_SCL",
            width=0.5,
        )

        # I2C_SDA (Top finish): F20 -> F23 (J2.4 SDA)
        self.add_route(
            [grid_xy(20, "F"), j2_pads["4"]],
            layer="F.Cu",
            net_name="I2C_SDA",
            width=0.5,
        )

        # 4. Crisp PCB Assembly & Pin Labels (Cmts.User top, mirrored B.Fab bottom)
        self.add_text("DONA 3x7 v2.2 (FLAT) | BLUE=Bottom Wire | RED=Top Wire | F20=Pass-Thru", 44.0, 28.8, layer="Cmts.User", size=0.78, thickness=0.13)
        self.add_text("USB", 4.6, 13.7, layer="Cmts.User", size=0.8)
        self.add_text("D6", *self._offset_xy(u1_pads["9"], 0.0, -1.7), layer="Cmts.User", size=0.68)
        self.add_text("D2", *self._offset_xy(u1_pads["5"], 0.0, -1.7), layer="Cmts.User", size=0.68)
        self.add_text("GND", *self._offset_xy(u1_pads["4"], 0.0, -1.7), layer="Cmts.User", size=0.62)
        self.add_text("3V3", *self._offset_xy(u1_pads["17"], 0.0, -1.7), layer="Cmts.User", size=0.68)
        self.add_text("A4", *self._offset_xy(u1_pads["23"], 0.0, -1.7), layer="Cmts.User", size=0.68)
        self.add_text("A5", *self._offset_xy(u1_pads["24"], 0.0, -1.7), layer="Cmts.User", size=0.68)
        self.add_text("5V", *self._offset_xy(u1_pads["27"], 0.0, -1.7), layer="Cmts.User", size=0.68)
        self.add_text("GND", *self._offset_xy(u1_pads["29"], 0.0, -1.7), layer="Cmts.User", size=0.62)

        # HLK-LD2410C J1 labels (above J4..J8, matching photo order TX RX OUT GND VCC)
        self.add_text("TX", *self._offset_xy(j1_pads["5"], 0.0, -1.9), layer="Cmts.User", size=0.6)
        self.add_text("RX", *self._offset_xy(j1_pads["4"], 0.0, -1.9), layer="Cmts.User", size=0.6)
        self.add_text("OUT", *self._offset_xy(j1_pads["3"], 0.0, -1.9), layer="Cmts.User", size=0.58)
        self.add_text("GND", *self._offset_xy(j1_pads["2"], 0.0, -1.9), layer="Cmts.User", size=0.56)
        self.add_text("5V", *self._offset_xy(j1_pads["1"], 0.0, -1.9), layer="Cmts.User", size=0.6)

        # LED J3 labels (left of B20..C20)
        self.add_text("J3 DIN", *self._offset_xy(j3_pads["1"], -3.0, 0.0), layer="Cmts.User", size=0.62)
        self.add_text("GND", *self._offset_xy(j3_pads["2"], -2.4, 0.0), layer="Cmts.User", size=0.62)

        # BME680 J2 labels (to the right of C23..H23, clear of col 24 track)
        self.add_text("VCC", *self._offset_xy(j2_pads["1"], 5.2, 0.0), layer="Cmts.User", size=0.65)
        self.add_text("GND", *self._offset_xy(j2_pads["2"], 5.2, 0.0), layer="Cmts.User", size=0.65)
        self.add_text("SCL", *self._offset_xy(j2_pads["3"], 5.1, 0.0), layer="Cmts.User", size=0.65)
        self.add_text("SDA", *self._offset_xy(j2_pads["4"], 5.1, 0.0), layer="Cmts.User", size=0.65)
        self.add_text("SDO", *self._offset_xy(j2_pads["5"], 5.2, 0.0), layer="Cmts.User", size=0.65)
        self.add_text("CS", *self._offset_xy(j2_pads["6"], 5.0, 0.0), layer="Cmts.User", size=0.65)

        self.add_text("F20", *self._offset_xy(grid_xy(20, "F"), -1.8, 0.0), layer="Cmts.User", size=0.62)

        self.add_text(
            "BOTTOM SOLDER SIDE (B.Cu Bare Wire | Pass I2C_SDA Up Through F20)",
            44.0,
            28.8,
            layer="B.Fab",
            size=0.76,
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
\t\t(title "Dona Care Station - 3x7 cm Perfboard (Option 1 All-Flat)")
\t\t(date "2026-12-12")
\t\t(rev "v2.2")
\t\t(company "Dona Smart Home Assistant")
\t\t(comment 1 "24x10 Holes @ 2.54 mm Pitch (70 x 30 mm) — Bare Tinned Copper Wire")
\t\t(comment 2 "Flat HLK-LD2410C (J4..J8) & Flat BME680 (C23..H23), ~6.8 cm apart")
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
