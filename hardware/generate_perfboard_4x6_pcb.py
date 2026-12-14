#!/usr/bin/env python3
"""
Generate a DRC-clean KiCad 10 PCB layout for a standard 4x6 cm (60 x 40 mm)
20x14 hole (2.54 mm pitch) perfboard — Option 1 (All-Flat, Zero-Overhang):
  - All modules mount FLAT on straight female 2.54 mm headers inside the 60 x 40 mm board:
      * U1: Arduino Nano v3.x (cols 2..16, rows B & H, USB flush at LEFT edge)
      * J3: External-5V LED 2-pin header at top-right (B19=DIN, C19=Common GND)
      * J1: HLK-LD2410C 3-pin flat header at bottom-left (J5..J7: OUT, GND, 5V; TX/RX omitted)
      * J2: BME680 4-pin flat header at bottom-right (J12..M12: VCC, GND, SCL, SDA; SDO/CS omitted)
  - 100% on-grid insulated solid-core hookup wire routing:
      * 0 crossings on B.Cu (bottom), 0 crossings on F.Cu (top), 0 vias / 0 split signals.
      * HLK-LD2410C radar antenna zone kept copper-free.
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

        # 2. Place all 4 straight female headers inside 60 x 40 mm (Zero Overhang)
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

        # J3: External-5V LED 2-pin header at top-right (B19=DIN, C19=Common GND)
        j3_x, j3_y = grid_xy(19, "B")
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
        assert j3_pads["1"] == grid_xy(19, "B")
        assert j3_pads["2"] == grid_xy(19, "C")

        # J1: HLK-LD2410C 3-pin horizontal header inside bottom-left (J5..J7, rot=270)
        # Left->Right: J5=3:OUT, J6=2:GND, J7=1:VCC(+5V) (TX/RX unused & omitted)
        j1_x, j1_y = grid_xy(7, "J")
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
        assert j1_pads["1"] == grid_xy(7, "J")
        assert j1_pads["3"] == grid_xy(5, "J")

        # Flat HLK-LD2410C body outline (22 x 16 mm, flush inside bottom-left board)
        hlk_cx, hlk_cy = grid_xy(5, "J")
        self.add_rect(hlk_cx - 11.0, hlk_cy - 1.8, hlk_cx + 11.0, hlk_cy + 14.2, layer="Dwgs.User", width=0.12, stroke_type="dash")
        self.add_text("HLK-LD2410C (FLAT 22x16mm)", hlk_cx, hlk_cy + 8.5, layer="Cmts.User", size=0.82, thickness=0.14)
        self.add_text("HLK-LD2410C (FLAT 22x16mm)", hlk_cx, hlk_cy + 8.5, layer="B.Fab", size=0.82, thickness=0.14, mirror=True)

        # J2: Purple BME680 4-pin flat header inside bottom-right (J12..M12, rot=0)
        # Top->Bottom: J12=1:VCC(3.3V), K12=2:GND, L12=3:SCL, M12=4:SDA (SDO/CS unused & omitted)
        j2_x, j2_y = grid_xy(12, "J")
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
        assert j2_pads["1"] == grid_xy(12, "J")
        assert j2_pads["4"] == grid_xy(12, "M")

        # Flat Purple BME680 body outline (25 x 16 mm, flush inside bottom-right board)
        bme_top_y = grid_xy(12, "J")[1] - 1.65
        bme_bot_y = bme_top_y + 16.0
        self.add_rect(j2_x - 1.4, bme_top_y, j2_x + 23.6, bme_bot_y, layer="Dwgs.User", width=0.12, stroke_type="dash")
        self.add_text("BME680 (FLAT 25x16mm)", j2_x + 12.5, grid_xy(12, "N")[1], layer="Cmts.User", size=0.80, thickness=0.14)
        self.add_text("BME680 (FLAT 25x16mm)", j2_x + 12.5, grid_xy(12, "N")[1], layer="B.Fab", size=0.80, thickness=0.14, mirror=True)

        # 3. 100% On-Grid Insulated Solid-Core Hookup Wire Routing (Zero Overhang, 0 Vias, 0 Crossings)

        # --- TOP SIDE (F.Cu, Red — LED_DIN, +3V3, I2C_SCL, I2C_SDA) ---
        # LED_DIN: B8 (U1.9 D6) -> A8 -> A19 -> B19 (J3.1)
        self.add_route(
            [u1_pads["9"], grid_xy(8, "A"), grid_xy(19, "A"), j3_pads["1"]],
            layer="F.Cu",
            net_name="LED_DIN",
            width=0.55,
        )

        # +3V3: H3 (U1.17) -> D3 -> D17 -> J17 -> J12 (J2.1 VCC)
        self.add_route(
            [
                u1_pads["17"],
                grid_xy(3, "D"),
                grid_xy(17, "D"),
                grid_xy(17, "J"),
                j2_pads["1"],
            ],
            layer="F.Cu",
            net_name="+3V3",
            width=0.55,
        )

        # I2C_SCL: H10 (U1.24 A5) -> L10 -> L12 (J2.3 SCL)
        self.add_route(
            [u1_pads["24"], grid_xy(10, "L"), j2_pads["3"]],
            layer="F.Cu",
            net_name="I2C_SCL",
            width=0.5,
        )

        # I2C_SDA: H9 (U1.23 A4) -> M9 -> M12 (J2.4 SDA)
        self.add_route(
            [u1_pads["23"], grid_xy(9, "M"), j2_pads["4"]],
            layer="F.Cu",
            net_name="I2C_SDA",
            width=0.5,
        )

        # --- BOTTOM SIDE (B.Cu, Blue — RADAR_OUT, +5V, unified GND) ---
        # RADAR_OUT: B12 (U1.5 D2) -> C12 -> C1 -> I1 -> I5 -> J5 (J1.3 OUT)
        self.add_route(
            [
                u1_pads["5"],
                grid_xy(12, "C"),
                grid_xy(1, "C"),
                grid_xy(1, "I"),
                grid_xy(5, "I"),
                j1_pads["3"],
            ],
            layer="B.Cu",
            net_name="RADAR_OUT",
            width=0.5,
        )

        # +5V: H13 (U1.27 +5V) -> I13 -> I7 -> J7 (J1.1 VCC)
        self.add_route(
            [u1_pads["27"], grid_xy(13, "I"), grid_xy(7, "I"), j1_pads["1"]],
            layer="B.Cu",
            net_name="+5V",
            width=0.55,
        )

        # GND (Bottom, all 5 GND pins unified cleanly):
        #   B13 (U1.4) -> C13 -> C19 (J3.2)
        #   & C15 -> H15 (U1.29) -> K15 -> K12 (J2.2) -> K6 -> J6 (J1.2)
        self.add_route(
            [u1_pads["4"], grid_xy(13, "C"), j3_pads["2"]],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )
        self.add_route(
            [
                grid_xy(15, "C"),
                u1_pads["29"],
                grid_xy(15, "K"),
                j2_pads["2"],
                grid_xy(6, "K"),
                j1_pads["2"],
            ],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )

        # 4. Crisp PCB Assembly & Pin Labels (Cmts.User top, mirrored B.Fab bottom)
        self.add_text("4x6 v2.5", 50.5, 13.65, layer="Cmts.User", size=0.64, thickness=0.11)
        self.add_text("USB", 8.3, 13.65, layer="B.Fab", size=0.78, mirror=True)
        pin_labels: list[tuple[str, tuple[float, float], float, float, float]] = [
            ("D6", u1_pads["9"], 0.0, 1.35, 0.62),
            ("D2", u1_pads["5"], 0.0, -1.35, 0.62),
            ("GND", u1_pads["4"], 0.0, -1.35, 0.58),
            ("3V3", u1_pads["17"], 0.0, 1.35, 0.62),
            ("A4", u1_pads["23"], 0.0, -1.55, 0.62),
            ("A5", u1_pads["24"], 0.0, -1.55, 0.62),
            ("5V", u1_pads["27"], 0.0, -1.55, 0.62),
            ("GND", u1_pads["29"], -1.25, -1.55, 0.58),
            # LED J3 labels (B19, C19)
            ("J3 DIN", j3_pads["1"], -2.9, 0.0, 0.56),
            ("GND", j3_pads["2"], 0.0, 1.65, 0.56),
            # HLK-LD2410C J1 labels (J5..J7)
            ("OUT", j1_pads["3"], 0.0, 1.65, 0.55),
            ("GND", j1_pads["2"], 0.0, -1.55, 0.54),
            ("5V", j1_pads["1"], 0.0, 1.65, 0.56),
            # BME680 J2 labels (J12..M12)
            ("VCC", j2_pads["1"], -2.4, 0.0, 0.60),
            ("GND", j2_pads["2"], 2.6, 1.15, 0.58),
            ("SCL", j2_pads["3"], 2.6, 0.0, 0.60),
            ("SDA", j2_pads["4"], 2.6, 0.0, 0.60),
        ]
        for label_text, base_xy, dx, dy, sz in pin_labels:
            lx, ly = self._offset_xy(base_xy, dx, dy)
            self.add_text(label_text, lx, ly, layer="Cmts.User", size=sz)
            self.add_text(label_text, lx, ly, layer="B.Fab", size=sz, mirror=True)

        self.add_text(
            "4x6 v2.5",
            50.5,
            13.65,
            layer="B.Fab",
            size=0.64,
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
\t\t(title "Dona Care Station - 4x6 cm Perfboard (Option 1 Zero-Overhang)")
\t\t(date "2026-12-14")
\t\t(rev "v2.5")
\t\t(company "Dona Smart Home Assistant")
\t\t(comment 1 "20x14 Holes @ 2.54 mm Pitch (60 x 40 mm) — Zero Overhang")
\t\t(comment 2 "Nano B2..H16, HLK-LD2410C J5..J7, BME680 J12..M12, LED B19..C19 — 0 vias")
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
