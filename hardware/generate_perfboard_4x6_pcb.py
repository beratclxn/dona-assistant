#!/usr/bin/env python3
"""
Generate a DRC-clean KiCad 10 PCB layout for a standard 4x6 cm (60 x 40 mm)
20x14 hole (2.54 mm pitch) perfboard — Option 1 (All-Flat, Insulated Solid-Core Wire):
  - All modules mount FLAT on straight female 2.54 mm headers (no vertical modules).
  - Maximum diagonal thermal separation between HLK-LD2410C and BME680:
      * U1: Arduino Nano v3.x (cols 2..16, rows C & I, USB at LEFT edge)
      * J1: HLK-LD2410C 3-pin flat header at bottom-left edge (N6..N8: OUT, GND, 5V; TX/RX omitted)
      * J3: External-5V LED 2-pin header at top-right edge (A17=DIN, A18=Common GND)
      * J2: BME680 4-pin flat header at middle-right edge (C19..F19: VCC, GND, SCL, SDA; SDO/CS omitted)
  - 100% on-grid insulated solid-core hookup wire routing:
      * 0 crossings on B.Cu (bottom), 0 crossings on F.Cu (top), 0 vias / 0 split signals.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from generate_perfboard_pcb import NETS, OUT_DIR, PerfboardPCBBuilder  # noqa: E402

BOARD_W = 60.0
BOARD_H = 40.0
PITCH = 2.54
COLS = 20
ROWS = 14
ROW_LETTERS = "ABCDEFGHIJKLMN"

# Centered 20x14 grid inside 60 x 40 mm:
GRID_X0 = 5.87
GRID_Y0 = 3.49


def grid_xy(col: int, row: str | int) -> tuple[float, float]:
    """Return board (x, y) in mm for 1-based col (1..20) and row ('A'..'N' or 0..13)."""
    r_idx = ROW_LETTERS.index(row.upper()) if isinstance(row, str) else int(row)
    if not (1 <= col <= COLS and 0 <= r_idx < ROWS):
        raise ValueError(f"Out of 20x14 perfboard grid: col={col}, row={row}")
    return (round(GRID_X0 + (col - 1) * PITCH, 4), round(GRID_Y0 + r_idx * PITCH, 4))


class Perfboard4x6Builder(PerfboardPCBBuilder):
    """KiCad 10 PCB builder for the 4x6 cm (20x14 holes) perfboard layout."""

    def build(self) -> str:
        # 1. Board outline (4x6 cm = 60 x 40 mm) and 20x14 perfboard hole guides
        self.add_rect(0.0, 0.0, BOARD_W, BOARD_H, layer="Edge.Cuts", width=0.15)
        for r in range(ROWS):
            _, ry = grid_xy(1, r)
            self.add_text(ROW_LETTERS[r], 3.8, ry, layer="Cmts.User", size=0.8, thickness=0.13)
            self.add_text(ROW_LETTERS[r], BOARD_W - 3.8, ry, layer="Cmts.User", size=0.8, thickness=0.13)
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
        for idx, (mx, my) in enumerate([(2.0, 2.0), (58.0, 2.0), (2.0, 38.0), (58.0, 38.0)], start=1):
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
        # U1: Arduino Nano v3.x (rot=270: Pin 1 TX=C16, Pin 15 D12=C2, Pin 16 D13=I2, Pin 30 VIN=I16)
        u1_x, u1_y = grid_xy(16, "C")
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
        assert u1_pads["1"] == grid_xy(16, "C")
        assert u1_pads["15"] == grid_xy(2, "C")
        assert u1_pads["16"] == grid_xy(2, "I")
        assert u1_pads["30"] == grid_xy(16, "I")

        # J1: HLK-LD2410C 3-pin horizontal header at bottom-left edge (N6..N8, rot=270)
        # Left->Right: N6=3:OUT, N7=2:GND, N8=1:VCC(+5V) (TX/RX unused & omitted)
        j1_x, j1_y = grid_xy(8, "N")
        j1_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x03_P2.54mm_Vertical",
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
            ref_at=(2.54, -2.5, 0.0),
            val_at=(2.54, 2.5, 0.0),
            hide_ref=True,
            hide_val=True,
        )
        assert j1_pads["1"] == grid_xy(8, "N")
        assert j1_pads["3"] == grid_xy(6, "N")

        # Flat HLK-LD2410C overhang outline (22 x 16 mm extending below bottom edge)
        hlk_cx, hlk_cy = grid_xy(6, "N")
        self.add_rect(hlk_cx - 11.0, hlk_cy - 1.8, hlk_cx + 11.0, hlk_cy + 14.2, layer="Dwgs.User", width=0.12, stroke_type="dash")
        self.add_text("HLK-LD2410C (FLAT 22x16mm)", hlk_cx, hlk_cy + 8.0, layer="Cmts.User", size=0.9, thickness=0.15)
        self.add_text("HLK-LD2410C (FLAT 22x16mm)", hlk_cx, hlk_cy + 8.0, layer="B.Fab", size=0.9, thickness=0.15, mirror=True)

        # J3: External-5V LED 2-pin header at top-right edge (A17=DIN, A18=Common GND)
        j3_x, j3_y = grid_xy(17, "A")
        j3_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x02_P2.54mm_Vertical",
            "J3",
            "LED_OUT_2PIN",
            j3_x,
            j3_y,
            rot=90.0,
            pad_nets={"1": "LED_DIN", "2": "GND"},
            ref_at=(0.0, -2.2, 0.0),
            val_at=(0.0, 5.0, 0.0),
            hide_ref=True,
            hide_val=True,
        )
        assert j3_pads["1"] == grid_xy(17, "A")
        assert j3_pads["2"] == grid_xy(18, "A")

        # J2: Purple BME680 4-pin flat header at middle-right edge (C19..F19, rot=0)
        # Top->Bottom: C19=1:VCC(3.3V), D19=2:GND, E19=3:SCL, F19=4:SDA (SDO/CS unused & omitted)
        j2_x, j2_y = grid_xy(19, "C")
        j2_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x04_P2.54mm_Vertical",
            "J2",
            "BME680_4PIN",
            j2_x,
            j2_y,
            rot=0.0,
            pad_nets={
                "1": "+3V3",
                "2": "GND",
                "3": "I2C_SCL",
                "4": "I2C_SDA",
            },
            ref_at=(0.0, -2.38, 0.0),
            val_at=(0.0, 10.0, 0.0),
            hide_ref=True,
            hide_val=True,
        )
        assert j2_pads["1"] == grid_xy(19, "C")
        assert j2_pads["4"] == grid_xy(19, "F")

        # Flat Purple BME680 overhang outline (25 x 16 mm extending right into cool open air)
        bme_top_y = grid_xy(19, "C")[1] - 1.65
        bme_bot_y = grid_xy(19, "H")[1] + 1.65
        bme_mid_y = (bme_top_y + bme_bot_y) / 2.0
        self.add_rect(j2_x - 1.4, bme_top_y, j2_x + 23.6, bme_bot_y, layer="Dwgs.User", width=0.12, stroke_type="dash")
        self.add_text("BME680 (FLAT ->)", j2_x + 17.0, bme_mid_y, layer="Cmts.User", size=0.82, thickness=0.14)
        self.add_text("BME680 (FLAT)", j2_x + 17.0, bme_mid_y, layer="B.Fab", size=0.82, thickness=0.14, mirror=True)

        # 3. 100% On-Grid Insulated Solid-Core Hookup Wire Routing
        #    ZERO crossings on B.Cu, ZERO crossings on F.Cu, ZERO vias / ZERO split signals!

        # --- BOTTOM SIDE (B.Cu, Blue — LED_DIN, I2C_SDA, unified GND) ---
        # LED_DIN: C8 (U1.9 D6) -> A8 -> A17 (J3.1)
        self.add_route(
            [
                u1_pads["9"],
                grid_xy(8, "A"),
                j3_pads["1"],
            ],
            layer="B.Cu",
            net_name="LED_DIN",
            width=0.55,
        )

        # I2C_SDA: I9 (U1.23 A4) -> F9 -> F19 (J2.4 SDA)
        self.add_route(
            [u1_pads["23"], grid_xy(9, "F"), j2_pads["4"]],
            layer="B.Cu",
            net_name="I2C_SDA",
            width=0.5,
        )

        # GND (Bottom, all 5 GND pins unified cleanly):
        #   C13 (U1.4) -> B13 -> B18 -> A18 (J3.2)
        #   & B18 -> D18 -> D19 (J2.2) -> D20 -> M20 -> M7 -> N7 (J1.2)
        #   & M15 -> I15 (U1.29)
        self.add_route(
            [
                u1_pads["4"],
                grid_xy(13, "B"),
                grid_xy(18, "B"),
                j3_pads["2"],
            ],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )
        self.add_route(
            [
                grid_xy(18, "B"),
                grid_xy(18, "D"),
                j2_pads["2"],
                grid_xy(20, "D"),
                grid_xy(20, "M"),
                grid_xy(7, "M"),
                j1_pads["2"],
            ],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )
        self.add_route([grid_xy(15, "M"), u1_pads["29"]], layer="B.Cu", net_name="GND", width=0.6)

        # --- TOP SIDE (F.Cu, Red — +3V3, I2C_SCL, +5V, RADAR_OUT) ---
        # +3V3: I3 (U1.17) -> D3 -> D18 -> C18 -> C19 (J2.1 VCC)
        self.add_route(
            [
                u1_pads["17"],
                grid_xy(3, "D"),
                grid_xy(18, "D"),
                grid_xy(18, "C"),
                j2_pads["1"],
            ],
            layer="F.Cu",
            net_name="+3V3",
            width=0.55,
        )

        # I2C_SCL: I10 (U1.24 A5) -> E10 -> E19 (J2.3 SCL)
        self.add_route(
            [u1_pads["24"], grid_xy(10, "E"), j2_pads["3"]],
            layer="F.Cu",
            net_name="I2C_SCL",
            width=0.5,
        )

        # +5V: I13 (U1.27 +5V) -> N13 -> N8 (J1.1 VCC)
        self.add_route(
            [u1_pads["27"], grid_xy(13, "N"), j1_pads["1"]],
            layer="F.Cu",
            net_name="+5V",
            width=0.55,
        )

        # RADAR_OUT: C12 (U1.5 D2) -> B12 -> B1 -> M1 -> M6 -> N6 (J1.3 OUT)
        self.add_route(
            [
                u1_pads["5"],
                grid_xy(12, "B"),
                grid_xy(1, "B"),
                grid_xy(1, "M"),
                grid_xy(6, "M"),
                j1_pads["3"],
            ],
            layer="F.Cu",
            net_name="RADAR_OUT",
            width=0.5,
        )

        # 4. Crisp PCB Assembly & Pin Labels (Cmts.User top, mirrored B.Fab bottom)
        self.add_text("TOP (F.Cu Red) | 4x6 cm | 0 Vias", 42.5, 38.8, layer="Cmts.User", size=0.60, thickness=0.11)
        self.add_text("USB", 8.3, 16.2, layer="B.Fab", size=0.78, mirror=True)
        pin_labels: list[tuple[str, tuple[float, float], float, float, float]] = [
            ("D6", u1_pads["9"], 0.0, 1.35, 0.65),
            ("D2", u1_pads["5"], 0.0, 1.35, 0.65),
            ("GND", u1_pads["4"], 0.0, 1.35, 0.60),
            ("3V3", u1_pads["17"], 0.0, 1.35, 0.65),
            ("A4", u1_pads["23"], 0.0, 1.35, 0.62),
            ("A5", u1_pads["24"], 0.0, 1.35, 0.62),
            ("5V", u1_pads["27"], 0.0, -1.55, 0.65),
            ("GND", u1_pads["29"], 0.0, -1.55, 0.60),
            # HLK-LD2410C J1 labels (below N6..N8)
            ("OUT", j1_pads["3"], 0.0, 1.85, 0.55),
            ("GND", j1_pads["2"], 0.0, 1.85, 0.54),
            ("5V", j1_pads["1"], 0.0, 1.85, 0.58),
            # LED J3 labels (clear of A17..A18 & B13..B18 blue trace)
            ("J3 DIN", j3_pads["1"], 0.0, 1.55, 0.56),
            ("GND", j3_pads["2"], 2.7, 0.0, 0.58),
            # BME680 J2 labels (cleanly outside board edge x=60, inside BME680 outline)
            ("VCC", j2_pads["1"], 10.6, 0.0, 0.65),
            ("GND", j2_pads["2"], 10.6, 0.0, 0.65),
            ("SCL", j2_pads["3"], 10.6, 0.0, 0.65),
            ("SDA", j2_pads["4"], 10.6, 0.0, 0.65),
        ]
        for label_text, base_xy, dx, dy, sz in pin_labels:
            lx, ly = self._offset_xy(base_xy, dx, dy)
            self.add_text(label_text, lx, ly, layer="Cmts.User", size=sz)
            self.add_text(label_text, lx, ly, layer="B.Fab", size=sz, mirror=True)

        self.add_text(
            "BOTTOM MIRRORED (B.Cu Blue) | 4x6 cm | 0 Vias",
            42.5,
            38.8,
            layer="B.Fab",
            size=0.58,
            thickness=0.11,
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
\t\t(title "Dona Care Station - 4x6 cm Perfboard (Option 1 All-Flat)")
\t\t(date "2026-12-14")
\t\t(rev "v2.4")
\t\t(company "Dona Smart Home Assistant")
\t\t(comment 1 "20x14 Holes @ 2.54 mm Pitch (60 x 40 mm) — Insulated Solid-Core Wire")
\t\t(comment 2 "Flat HLK-LD2410C 3-pin (N6..N8) & Flat BME680 4-pin (C19..F19), 0 vias")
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


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    builder = Perfboard4x6Builder()
    pcb_text = builder.build()
    pcb_path = os.path.join(OUT_DIR, "dona-perfboard-4x6.kicad_pcb")
    with open(pcb_path, "w", encoding="utf-8") as f:
        f.write(pcb_text)
    print("Wrote:", pcb_path)


if __name__ == "__main__":
    main()
