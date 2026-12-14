#!/usr/bin/env python3
"""
Generate a DRC-clean KiCad 10 PCB layout for a standard 4x6 cm (60 x 40 mm)
20x14 hole (2.54 mm pitch) perfboard — Option 1 (All-Flat, Zero-Overhang, NANO FACE-DOWN):
  - All modules mount FLAT on straight female 2.54 mm headers inside the 60 x 40 mm board:
      * U1: Arduino Nano v3.x mounted UPSIDE-DOWN / FACE-DOWN (USB at LEFT edge, cols 2..16):
            - Top Row G (Power/Analog): G3=3V3, G9=A4(SDA), G10=A5(SCL), G13=5V, G15=GND
            - Bottom Row M (Digital):   M8=D6(LED), M12=D2(RADAR), M13=GND
      * J1: HLK-LD2410C 3-pin flat header at top-left (E3..E5: 5V, GND, OUT; TX/RX omitted)
      * J2: BME680 4-pin flat header at top-right (A12..D12: VCC, GND, SCL, SDA; SDO/CS omitted)
      * J3: External-5V LED 2-pin header at bottom-right (M19=DIN, L19=Common GND)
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

        # 2. Place all 4 straight female headers inside 60 x 40 mm (Zero Overhang, NANO FACE-DOWN)
        # U1: Arduino Nano v3.x mounted FACE-DOWN (rot=270: Cols 2..16, Top Row G=Power/Analog, Bottom Row M=Digital)
        u1_x, u1_y = grid_xy(16, "G")
        u1_pads = self.add_footprint(
            "Module",
            "Arduino_Nano",
            "U1",
            "Arduino_Nano_v3_FLIPPED",
            u1_x,
            u1_y,
            rot=270.0,
            pad_nets={
                "2": "GND",
                "4": "+5V",
                "7": "I2C_SCL",
                "8": "I2C_SDA",
                "14": "+3V3",
                "22": "LED_DIN",
                "26": "RADAR_OUT",
                "27": "GND",
            },
            ref_at=(17.78, -7.62, 90.0),
            val_at=(17.78, 7.62, 90.0),
            hide_val=True,
        )
        assert u1_pads["1"] == grid_xy(16, "G")
        assert u1_pads["15"] == grid_xy(2, "G")
        assert u1_pads["16"] == grid_xy(2, "M")
        assert u1_pads["30"] == grid_xy(16, "M")
        assert u1_pads["14"] == grid_xy(3, "G")   # 3V3
        assert u1_pads["8"] == grid_xy(9, "G")    # A4 (I2C_SDA)
        assert u1_pads["7"] == grid_xy(10, "G")   # A5 (I2C_SCL)
        assert u1_pads["4"] == grid_xy(13, "G")   # +5V
        assert u1_pads["2"] == grid_xy(15, "G")   # GND
        assert u1_pads["22"] == grid_xy(8, "M")   # D6 (LED_DIN)
        assert u1_pads["26"] == grid_xy(12, "M")  # D2 (RADAR_OUT)
        assert u1_pads["27"] == grid_xy(13, "M")  # GND

        # J3: External-5V LED 2-pin header at bottom-right (M19=DIN, L19=Common GND)
        j3_x, j3_y = grid_xy(19, "M")
        j3_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x02_P2.54mm_Vertical",
            "J3",
            "LED_OUT_2PIN",
            j3_x,
            j3_y,
            rot=180.0,
            pad_nets={"1": "LED_DIN", "2": "GND"},
            ref_at=(0.0, -2.2, 0.0),
            val_at=(0.0, 5.0, 0.0),
            hide_ref=True,
            hide_val=True,
        )
        assert j3_pads["1"] == grid_xy(19, "M")
        assert j3_pads["2"] == grid_xy(19, "L")

        # J1: HLK-LD2410C 3-pin horizontal header inside top-left (E3..E5, rot=90, antenna faces UP)
        # Left->Right: E3=1:VCC(+5V), E4=2:GND, E5=3:OUT (TX/RX unused & omitted)
        j1_x, j1_y = grid_xy(3, "E")
        j1_pads = self.add_footprint(
            "Connector_PinHeader_2.54mm",
            "PinHeader_1x03_P2.54mm_Vertical",
            "J1",
            "HLK-LD2410C",
            j1_x,
            j1_y,
            rot=90.0,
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
        assert j1_pads["1"] == grid_xy(3, "E")
        assert j1_pads["2"] == grid_xy(4, "E")
        assert j1_pads["3"] == grid_xy(5, "E")

        # Flat HLK-LD2410C body outline (22 x 16 mm, extending UP inside top-left board)
        hlk_cx, hlk_cy = grid_xy(5, "E")
        self.add_rect(hlk_cx - 11.0, hlk_cy - 14.2, hlk_cx + 11.0, hlk_cy + 1.8, layer="Dwgs.User", width=0.12, stroke_type="dash")
        self.add_text("HLK-LD2410C (FLAT 22x16mm)", hlk_cx, hlk_cy - 8.5, layer="Cmts.User", size=0.82, thickness=0.14)
        self.add_text("HLK-LD2410C (FLAT 22x16mm)", hlk_cx, hlk_cy - 8.5, layer="B.Fab", size=0.82, thickness=0.14, mirror=True)

        # J2: Purple BME680 4-pin flat header inside top-right (A12..D12, rot=0)
        # Top->Bottom: A12=1:VCC(3.3V), B12=2:GND, C12=3:SCL, D12=4:SDA (SDO/CS unused & omitted)
        j2_x, j2_y = grid_xy(12, "A")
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
        assert j2_pads["1"] == grid_xy(12, "A")
        assert j2_pads["4"] == grid_xy(12, "D")

        # Flat Purple BME680 body outline (25 x 16 mm, flush inside top-right board)
        bme_top_y = grid_xy(12, "A")[1] - 1.65
        bme_bot_y = bme_top_y + 16.0
        self.add_rect(j2_x - 1.4, bme_top_y, j2_x + 23.6, bme_bot_y, layer="Dwgs.User", width=0.12, stroke_type="dash")
        self.add_text("BME680 (FLAT)", j2_x + 18.0, grid_xy(12, "D")[1], layer="Cmts.User", size=0.78, thickness=0.14)
        self.add_text("BME680 (FLAT)", j2_x + 18.0, grid_xy(12, "D")[1], layer="B.Fab", size=0.78, thickness=0.14, mirror=True)

        # 3. 100% On-Grid Insulated Solid-Core Hookup Wire Routing (Zero Overhang, 0 Vias, 0 Crossings)

        # --- TOP SIDE (F.Cu, Red — LED_DIN, +3V3, I2C_SDA, RADAR_OUT) ---
        # LED_DIN: M8 (U1.22 D6) -> N8 -> N19 -> M19 (J3.1)
        self.add_route(
            [u1_pads["22"], grid_xy(8, "N"), grid_xy(19, "N"), j3_pads["1"]],
            layer="F.Cu",
            net_name="LED_DIN",
            width=0.55,
        )

        # +3V3: G3 (U1.14 3V3) -> J3 -> J17 -> A17 -> A12 (J2.1 VCC)
        self.add_route(
            [
                u1_pads["14"],
                grid_xy(3, "J"),
                grid_xy(17, "J"),
                grid_xy(17, "A"),
                j2_pads["1"],
            ],
            layer="F.Cu",
            net_name="+3V3",
            width=0.55,
        )

        # I2C_SDA: G9 (U1.8 A4) -> D9 -> D12 (J2.4 SDA)
        self.add_route(
            [u1_pads["8"], grid_xy(9, "D"), j2_pads["4"]],
            layer="F.Cu",
            net_name="I2C_SDA",
            width=0.5,
        )

        # RADAR_OUT: M12 (U1.26 D2) -> L12 -> L1 -> F1 -> F5 -> E5 (J1.3 OUT)
        self.add_route(
            [
                u1_pads["26"],
                grid_xy(12, "L"),
                grid_xy(1, "L"),
                grid_xy(1, "F"),
                grid_xy(5, "F"),
                j1_pads["3"],
            ],
            layer="F.Cu",
            net_name="RADAR_OUT",
            width=0.5,
        )

        # --- BOTTOM SIDE (B.Cu, Blue — +5V, I2C_SCL, unified GND) ---
        # +5V: G13 (U1.4 5V) -> I13 -> I1 -> F1 -> F3 -> E3 (J1.1 VCC)
        self.add_route(
            [
                u1_pads["4"],
                grid_xy(13, "I"),
                grid_xy(1, "I"),
                grid_xy(1, "F"),
                grid_xy(3, "F"),
                j1_pads["1"],
            ],
            layer="B.Cu",
            net_name="+5V",
            width=0.55,
        )

        # I2C_SCL: G10 (U1.7 A5) -> C10 -> C12 (J2.3 SCL)
        self.add_route(
            [u1_pads["7"], grid_xy(10, "C"), j2_pads["3"]],
            layer="B.Cu",
            net_name="I2C_SCL",
            width=0.5,
        )

        # GND (Bottom, all 5 GND pins unified cleanly):
        #   M13 (U1.27) -> L13 -> L19 (J3.2)
        #   & L15 -> G15 (U1.2) -> B15 -> B12 (J2.2) -> B9 -> F9 -> F4 -> E4 (J1.2)
        self.add_route(
            [u1_pads["27"], grid_xy(13, "L"), j3_pads["2"]],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )
        self.add_route(
            [
                grid_xy(15, "L"),
                u1_pads["2"],
                grid_xy(15, "B"),
                j2_pads["2"],
                grid_xy(9, "B"),
                grid_xy(9, "F"),
                grid_xy(4, "F"),
                j1_pads["2"],
            ],
            layer="B.Cu",
            net_name="GND",
            width=0.6,
        )

        # 4. Crisp PCB Assembly & Pin Labels (Cmts.User top, mirrored B.Fab bottom)
        self.add_text("NANO FLIPPED", 50.8, 23.8, layer="Cmts.User", size=0.60, thickness=0.11)
        self.add_text("USB", 8.3, 26.35, layer="B.Fab", size=0.78, mirror=True)
        pin_labels: list[tuple[str, tuple[float, float], float, float, float]] = [
            ("3V3", u1_pads["14"], 0.0, -1.55, 0.62),
            ("A4", u1_pads["8"], 0.0, 1.35, 0.62),
            ("A5", u1_pads["7"], 0.0, 1.35, 0.62),
            ("5V", u1_pads["4"], 0.0, -1.55, 0.62),
            ("GND", u1_pads["2"], -1.25, 1.35, 0.58),
            ("D6", u1_pads["22"], 0.0, -1.55, 0.62),
            ("D2", u1_pads["26"], 0.0, 1.35, 0.62),
            ("GND", u1_pads["27"], 0.0, 1.35, 0.58),
            # LED J3 labels (M19, L19)
            ("J3 DIN", j3_pads["1"], -2.9, 0.0, 0.56),
            ("GND", j3_pads["2"], 0.0, -1.65, 0.56),
            # HLK-LD2410C J1 labels (E3..E5)
            ("5V", j1_pads["1"], 0.0, -1.65, 0.56),
            ("GND", j1_pads["2"], 0.0, -1.65, 0.54),
            ("OUT", j1_pads["3"], 0.0, -1.65, 0.55),
            # BME680 J2 labels (A12..D12)
            ("VCC", j2_pads["1"], -2.4, 0.0, 0.60),
            ("GND", j2_pads["2"], 2.6, -1.0, 0.58),
            ("SCL", j2_pads["3"], 2.6, 0.0, 0.60),
            ("SDA", j2_pads["4"], 2.6, 0.0, 0.60),
        ]
        for label_text, base_xy, dx, dy, sz in pin_labels:
            lx, ly = self._offset_xy(base_xy, dx, dy)
            self.add_text(label_text, lx, ly, layer="Cmts.User", size=sz)
            self.add_text(label_text, lx, ly, layer="B.Fab", size=sz, mirror=True)

        self.add_text(
            "NANO FLIPPED",
            50.8,
            23.8,
            layer="B.Fab",
            size=0.60,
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
\t\t(title "Dona Care Station - 4x6 cm Perfboard (Upside-Down Arduino Nano)")
\t\t(date "2026-12-14")
\t\t(rev "v2.6")
\t\t(company "Dona Smart Home Assistant")
\t\t(comment 1 "20x14 Holes @ 2.54 mm Pitch (60 x 40 mm) — Zero Overhang")
\t\t(comment 2 "Upside-Down Arduino Nano (Face-Down, USB Left) G2..M16 — 0 vias")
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
