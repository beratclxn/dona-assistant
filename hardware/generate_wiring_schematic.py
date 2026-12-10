#!/usr/bin/env python3
"""
Generate an ERC-clean KiCad 10 wiring diagram for the Dona Care Station:
  - Arduino Nano v3.x (USB to M5 MacBook @ 115200 baud)
  - BME680 6-pin 4-in-1 Sensor (VCC, GND, SCL->A5, SDA->A4, SDO->GND, CS->3.3V)
  - HLK-LD2410C mmWave Radar (OUT -> D2, 5V; TX/RX NC)
  - External-5V WS2812B LEDs (2-pin Perfboard Out: DIN via 330R -> D6, Common GND)
"""

from __future__ import annotations

import json
import os
import re
import uuid

OUT_DIR = os.path.dirname(os.path.abspath(__file__))
SYM_DIR = "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols"
PROJ_NAME = "dona-wiring"
ROOT_UUID = "d0a1b2c3-4455-6677-8899-000000000001"


def uid() -> str:
    return str(uuid.uuid4())


def extract_raw_symbol(lib_name: str, sym_name: str) -> str:
    path = os.path.join(SYM_DIR, f"{lib_name}.kicad_sym")
    txt = open(path, encoding="utf-8").read()
    m = re.search(rf'^\t\(symbol "{re.escape(sym_name)}"', txt, re.M)
    if not m:
        raise RuntimeError(f"Symbol {lib_name}:{sym_name} not found")
    start = m.start()
    depth = 0
    i = start
    while i < len(txt):
        if txt[i] == "(":
            depth += 1
        elif txt[i] == ")":
            depth -= 1
            if depth == 0:
                return txt[start : i + 1]
        i += 1
    raise RuntimeError(f"Unclosed symbol {lib_name}:{sym_name}")


def parse_top_blocks(sym_block: str) -> list[str]:
    inner_start = sym_block.find("\n") + 1
    inner_end = sym_block.rfind(")")
    body = sym_block[inner_start:inner_end]
    items: list[str] = []
    i = 0
    while i < len(body):
        if body[i] == "(":
            d = 0
            s = i
            in_str = False
            esc = False
            while i < len(body):
                ch = body[i]
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = not in_str
                elif not in_str:
                    if ch == "(":
                        d += 1
                    elif ch == ")":
                        d -= 1
                        if d == 0:
                            items.append(body[s : i + 1])
                            break
                i += 1
        i += 1
    return items


def build_lib_symbol(lib_name: str, sym_name: str) -> str:
    raw = extract_raw_symbol(lib_name, sym_name)
    ext_m = re.search(r'\(extends "([^"]+)"\)', raw)
    if not ext_m:
        shifted = "\n".join("\t" + ln for ln in raw.splitlines())
        return shifted.replace(f'\t\t(symbol "{sym_name}"', f'\t\t(symbol "{lib_name}:{sym_name}"', 1)

    parent_name = ext_m.group(1)
    parent_raw = extract_raw_symbol(lib_name, parent_name)
    p_items = parse_top_blocks(parent_raw)
    c_items = parse_top_blocks(raw)
    c_props = {re.match(r'\(property "([^"]+)"', x).group(1): x for x in c_items if x.startswith('(property "')}
    out_parts = [f'\t\t(symbol "{lib_name}:{sym_name}"']
    for it in p_items:
        pm = re.match(r'\(property "([^"]+)"', it)
        blk = it
        if pm and pm.group(1) in c_props:
            blk = c_props[pm.group(1)]
        elif it.startswith(f'(symbol "{parent_name}_'):
            blk = it.replace(f'(symbol "{parent_name}_', f'(symbol "{sym_name}_', 1)
        for idx, ln in enumerate(blk.splitlines()):
            out_parts.append(("\t\t\t" + ln) if idx == 0 else ("\t" + ln))
    out_parts.append("\t\t)")
    return "\n".join(out_parts)


def get_symbol_pins(lib_sym_text: str):
    pin_re = re.compile(
        r'\(pin\s+(\w+)\s+\w+\s*\n?\s*\(at\s+([\d.\-]+)\s+([\d.\-]+)\s+(\d+)\)\s*\n?\s*\(length\s+([\d.]+)\).*?\(name\s+"([^"]*)".*?\(number\s+"([^"]*)"',
        re.S,
    )
    pins = {}
    for ptype, px, py, ang, length, pname, pnum in pin_re.findall(lib_sym_text):
        pins.setdefault(pnum, []).append((pname, ptype, float(px), float(py), int(ang), float(length)))
    return pins


def pin_world_pos(sx: float, sy: float, rot: int, px: float, py: float):
    rot = rot % 360
    if rot == 0:
        rx, ry = px, py
    elif rot == 90:
        rx, ry = -py, px
    elif rot == 180:
        rx, ry = -px, -py
    elif rot == 270:
        rx, ry = py, -px
    else:
        raise ValueError(rot)
    return (round(sx + rx, 4), round(sy - ry, 4))


class WiringSchematicBuilder:
    def __init__(self) -> None:
        self.lib_specs = [
            ("MCU_Module", "Arduino_Nano_v3.x"),
            ("Connector", "Conn_01x06_Pin"),
            ("Connector", "Conn_01x05_Pin"),
            ("Connector", "Conn_01x02_Pin"),
            ("Device", "R"),
            ("Device", "C"),
            ("power", "+5V"),
            ("power", "+3V3"),
            ("power", "GND"),
            ("power", "PWR_FLAG"),
        ]
        self.lib_blocks = {}
        self.lib_pins = {}
        for lib, name in self.lib_specs:
            qid = f"{lib}:{name}"
            blk = build_lib_symbol(lib, name)
            self.lib_blocks[qid] = blk
            self.lib_pins[qid] = get_symbol_pins(blk)

        self.elements: list[str] = []
        self.pwr_idx = 1
        self.flg_idx = 1

    def add_box(self, x1: float, y1: float, x2: float, y2: float, dash: bool = True, width: float = 0.254) -> None:
        stype = "dash" if dash else "solid"
        self.elements.append(
            f"""\t(polyline
\t\t(pts
\t\t\t(xy {x1} {y1}) (xy {x2} {y1}) (xy {x2} {y2}) (xy {x1} {y2}) (xy {x1} {y1})
\t\t)
\t\t(stroke
\t\t\t(width {width})
\t\t\t(type {stype})
\t\t)
\t\t(uuid "{uid()}")
\t)"""
        )

    def add_text(self, text: str, x: float, y: float, size: float = 1.6, bold: bool = False, justify: str = "left bottom") -> None:
        safe = text.replace('"', '\\"').replace("\n", "\\n")
        bold_str = "\n\t\t\t\t(bold yes)" if bold else ""
        self.elements.append(
            f"""\t(text "{safe}"
\t\t(exclude_from_sim no)
\t\t(at {round(x,4)} {round(y,4)} 0)
\t\t(effects
\t\t\t(font
\t\t\t\t(size {size} {size}){bold_str}
\t\t\t)
\t\t\t(justify {justify})
\t\t)
\t\t(uuid "{uid()}")
\t)"""
        )

    def add_wire(self, x1: float, y1: float, x2: float, y2: float) -> None:
        x1, y1, x2, y2 = round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4)
        if x1 == x2 and y1 == y2:
            return
        self.elements.append(
            f"""\t(wire
\t\t(pts
\t\t\t(xy {x1} {y1}) (xy {x2} {y2})
\t\t)
\t\t(stroke
\t\t\t(width 0)
\t\t\t(type default)
\t\t)
\t\t(uuid "{uid()}")
\t)"""
        )

    def add_wires(self, pts) -> None:
        for a, b in zip(pts, pts[1:]):
            self.add_wire(a[0], a[1], b[0], b[1])

    def add_junction(self, x: float, y: float) -> None:
        self.elements.append(
            f"""\t(junction
\t\t(at {round(x,4)} {round(y,4)})
\t\t(diameter 0)
\t\t(color 0 0 0 0)
\t\t(uuid "{uid()}")
\t)"""
        )

    def add_label(self, name: str, x: float, y: float, rot: int = 0, justify: str = "left bottom") -> None:
        self.elements.append(
            f"""\t(label "{name}"
\t\t(at {round(x,4)} {round(y,4)} {rot})
\t\t(fields_autoplaced yes)
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.27 1.27)
\t\t\t)
\t\t\t(justify {justify})
\t\t)
\t\t(uuid "{uid()}")
\t)"""
        )

    def add_no_connect(self, x: float, y: float) -> None:
        self.elements.append(
            f"""\t(no_connect
\t\t(at {round(x,4)} {round(y,4)})
\t\t(uuid "{uid()}")
\t)"""
        )

    def place_symbol(
        self,
        lib_id: str,
        ref: str,
        value: str,
        x: float,
        y: float,
        rot: int = 0,
        ref_pos=None,
        val_pos=None,
        in_bom: str = "yes",
        footprint: str = "",
    ):
        x, y = round(x, 4), round(y, 4)
        rx, ry, rrot = ref_pos if ref_pos else (x, y - 3.81, 0)
        vx, vy, vrot = val_pos if val_pos else (x, y + 3.81, 0)
        ref_hide = "\n\t\t\t(hide yes)" if ref.startswith("#") else ""
        pins = self.lib_pins[lib_id]
        pin_entries = []
        world_pins = {}
        for pnum, plist in sorted(pins.items(), key=lambda kv: (len(kv[0]), kv[0])):
            pin_entries.append(f'\t\t(pin "{pnum}"\n\t\t\t(uuid "{uid()}")\n\t\t)')
            for pname, ptype, px, py, pang, plen in plist:
                wx, wy = pin_world_pos(x, y, rot, px, py)
                world_pins.setdefault(pnum, []).append((wx, wy, pname, ptype, pang))

        pin_block = "\n".join(pin_entries)
        self.elements.append(
            f"""\t(symbol
\t\t(lib_id "{lib_id}")
\t\t(at {x} {y} {rot})
\t\t(unit 1)
\t\t(exclude_from_sim no)
\t\t(in_bom {in_bom})
\t\t(on_board yes)
\t\t(dnp no)
\t\t(uuid "{uid()}")
\t\t(property "Reference" "{ref}"
\t\t\t(at {round(rx,4)} {round(ry,4)} {rrot})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t){ref_hide}
\t\t\t)
\t\t)
\t\t(property "Value" "{value}"
\t\t\t(at {round(vx,4)} {round(vy,4)} {vrot})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t)
\t\t)
\t\t(property "Footprint" "{footprint}"
\t\t\t(at {x} {y} 0)
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t\t(hide yes)
\t\t\t)
\t\t)
\t\t(property "Datasheet" "~"
\t\t\t(at {x} {y} 0)
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t\t(hide yes)
\t\t\t)
\t\t)
{pin_block}
\t\t(instances
\t\t\t(project "{PROJ_NAME}"
\t\t\t\t(path "/{ROOT_UUID}"
\t\t\t\t\t(reference "{ref}")
\t\t\t\t\t(unit 1)
\t\t\t\t)
\t\t\t)
\t\t)
\t)"""
        )
        return world_pins

    def add_power(self, pwr_name: str, x: float, y: float, rot: int = 0) -> None:
        x, y = round(x, 4), round(y, 4)
        if pwr_name == "PWR_FLAG":
            ref = f"#FLG{self.flg_idx:04d}"
            self.flg_idx += 1
            self.place_symbol(
                "power:PWR_FLAG",
                ref,
                "PWR_FLAG",
                x,
                y,
                rot=rot,
                ref_pos=(x, y, 0),
                val_pos=(x, y - 3.81, 0),
                in_bom="no",
            )
            return
        ref = f"#PWR{self.pwr_idx:04d}"
        self.pwr_idx += 1
        vpos = (x, y - 3.556, 0) if pwr_name in ("+5V", "+3V3") else (x, y + 3.81, 0)
        self.place_symbol(
            f"power:{pwr_name}",
            ref,
            pwr_name,
            x,
            y,
            rot=rot,
            ref_pos=(x, y + 6.35, 0),
            val_pos=vpos,
            in_bom="no",
        )

    def build(self) -> str:
        # ==============================================================
        # SECTION BOXES (A4 Landscape: 297 x 210 mm)
        # Note: KiCad A4 title block occupies bottom-right ~x>174, y>158
        # ==============================================================
        self.add_box(12.70, 12.70, 96.52, 99.06)
        self.add_text("1. HLK-LD2410C mmWave RADAR (5V)", 15.24, 17.78, size=1.8, bold=True)

        self.add_box(12.70, 104.14, 96.52, 187.96)
        self.add_text("2. EXTERNAL 5V LED OUTPUT (2-PIN)", 15.24, 109.22, size=1.8, bold=True)

        self.add_box(106.68, 12.70, 182.88, 152.40)
        self.add_text("3. ARDUINO NANO v3.x (USB -> MAC)", 109.22, 17.78, size=1.8, bold=True)

        self.add_box(193.04, 12.70, 284.48, 104.14)
        self.add_text("4. BME680 6-PIN I2C SENSOR (3.3V)", 195.58, 17.78, size=1.8, bold=True)

        self.add_box(193.04, 109.22, 284.48, 152.40)
        self.add_text("5. 3x7 cm PERFBOARD & WIRING SUMMARY", 195.58, 114.30, size=1.8, bold=True)

        # ==============================================================
        # SECTION 1: HLK-LD2410C mmWave Radar (J1)
        # ==============================================================
        # J1 placed at (38.10, 58.42) -> pins on right at x=43.18
        j1 = self.place_symbol(
            "Connector:Conn_01x05_Pin",
            "J1",
            "HLK-LD2410C",
            38.10,
            58.42,
            ref_pos=(38.10, 48.26, 0),
            val_pos=(38.10, 71.12, 0),
            footprint="Connector_PinHeader_2.54mm:PinHeader_1x05_P2.54mm_Vertical",
        )
        # Pin labels neatly on the LEFT of J1 (clear of pins/wires)
        self.add_text("1: VCC (5V)", 34.29, 53.98, size=1.27, justify="right bottom")
        self.add_text("2: GND", 34.29, 56.52, size=1.27, justify="right bottom")
        self.add_text("3: OUT -> D2", 34.29, 59.06, size=1.27, justify="right bottom")
        self.add_text("4: TX (NC)", 34.29, 61.60, size=1.27, justify="right bottom")
        self.add_text("5: RX (NC)", 34.29, 64.14, size=1.27, justify="right bottom")

        j1_5v = j1["1"][0][:2]   # (43.18, 53.34)
        j1_gnd = j1["2"][0][:2]  # (43.18, 55.88)
        j1_out = j1["3"][0][:2]  # (43.18, 58.42)
        j1_tx = j1["4"][0][:2]   # (43.18, 60.96)
        j1_rx = j1["5"][0][:2]   # (43.18, 63.50)

        # Pin 1 -> +5V & C1 decoupling
        self.add_wires([j1_5v, (53.34, j1_5v[1]), (53.34, 33.02)])
        self.add_power("+5V", 53.34, 33.02)

        self.place_symbol(
            "Device:C",
            "C1",
            "100nF",
            66.04,
            40.64,
            ref_pos=(71.12, 39.37, 0),
            val_pos=(71.12, 43.18, 0),
            footprint="Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P2.50mm",
        )
        self.add_wire(66.04, 36.83, 66.04, 33.02)
        self.add_power("+5V", 66.04, 33.02)
        self.add_wire(66.04, 44.45, 66.04, 48.26)
        self.add_power("GND", 66.04, 48.26)

        # Pin 2 -> GND (goes right to 58.42, up to 48.26, joins C1 GND — zero crossings)
        self.add_wires([j1_gnd, (58.42, j1_gnd[1]), (58.42, 48.26), (66.04, 48.26)])
        self.add_junction(66.04, 48.26)

        # Pin 4 & 5 -> No Connect
        self.add_no_connect(j1_tx[0], j1_tx[1])
        self.add_no_connect(j1_rx[0], j1_rx[1])

        self.add_text(
            "Default UART is 256000 baud (unused).\nConfigure range/sensitivity via Bluetooth\nin Hi-Link HLKRadarTool app; OUT -> D2.",
            15.24,
            93.98,
            size=1.27,
            justify="left bottom",
        )

        # ==============================================================
        # SECTION 2: External-5V WS2812B LED Output (J3, 2-pin: DIN + Common GND)
        # ==============================================================
        # J3 placed at (43.18, 154.94) -> pins on right at x=48.26
        j3 = self.place_symbol(
            "Connector:Conn_01x02_Pin",
            "J3",
            "LED_OUT_2PIN",
            43.18,
            154.94,
            ref_pos=(43.18, 149.86, 0),
            val_pos=(43.18, 162.56, 0),
            footprint="Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
        )
        self.add_text("1: DIN -> 330R -> D6", 39.37, 155.58, size=1.22, justify="right bottom")
        self.add_text("2: GND (Common)", 39.37, 158.12, size=1.22, justify="right bottom")

        j3_din = j3["1"][0][:2]  # (43.18, 154.94)
        j3_gnd = j3["2"][0][:2]  # (43.18, 157.48)

        # Pin 2 -> Common GND cleanly below Pin 1
        self.add_wires([j3_gnd, (53.34, j3_gnd[1]), (53.34, 170.18)])
        self.add_power("GND", 53.34, 170.18)

        # Pin 1 -> Series 330R (R1) -> LED_DIN_MCU -> Nano D6
        self.place_symbol(
            "Device:R",
            "R1",
            "330R",
            63.50,
            154.94,
            rot=90,
            ref_pos=(63.50, 151.13, 0),
            val_pos=(63.50, 158.75, 0),
            footprint="Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal",
        )
        self.add_wire(j3_din[0], j3_din[1], 59.69, 154.94)
        # R1 right pin at (67.31, 154.94) -> wired directly to Nano D6!

        self.add_text(
            "WS2812B LEDs powered by EXTERNAL 5V PSU.\nOnly 2 wires leave perfboard: DIN + Common GND.\nPlace 470uF cap across external 5V/GND at LED side.\nSet ENABLE_LED_RING 1 in dona_sensor_node.ino.",
            15.24,
            185.42,
            size=1.22,
            justify="left bottom",
        )

        # ==============================================================
        # SECTION 3: Arduino Nano v3.x (U1)
        # ==============================================================
        u1 = self.place_symbol(
            "MCU_Module:Arduino_Nano_v3.x",
            "U1",
            "Arduino_Nano_v3",
            144.78,
            96.52,
            ref_pos=(129.54, 71.12, 0),
            val_pos=(160.02, 124.46, 0),
            footprint="Module:Arduino_Nano",
        )

        # +5V out (pin 27 at (149.86, 71.12))
        u1_5v = u1["27"][0][:2]
        self.add_wire(u1_5v[0], u1_5v[1], u1_5v[0], 55.88)
        self.add_power("+5V", u1_5v[0], 55.88)

        # +3V3 out (pin 17 at (147.32, 71.12)) — jog left to avoid touching +5V or VIN
        u1_3v3 = u1["17"][0][:2]
        self.add_wires([u1_3v3, (u1_3v3[0], 64.77), (137.16, 64.77), (137.16, 55.88)])
        self.add_power("+3V3", 137.16, 55.88)

        # GND pins (4 & 29 at y=121.92) + PWR_FLAG on GND
        u1_gnd1 = u1["4"][0][:2]
        u1_gnd2 = u1["29"][0][:2]
        self.add_wire(u1_gnd1[0], u1_gnd1[1], u1_gnd1[0], 132.08)
        self.add_wire(u1_gnd2[0], u1_gnd2[1], u1_gnd2[0], 132.08)
        self.add_wire(u1_gnd1[0], 132.08, u1_gnd2[0], 132.08)
        self.add_junction(u1_gnd1[0], 132.08)
        self.add_power("GND", u1_gnd1[0], 132.08)
        self.add_power("PWR_FLAG", 134.62, 132.08)
        self.add_wire(134.62, 132.08, u1_gnd1[0], 132.08)

        # Point-to-point Left Wires:
        # 1) D2 (pin 5 at (132.08, 86.36)) <-> J1 Pin 3 (OUT at (43.18, 58.42))
        u1_d2 = u1["5"][0][:2]
        self.add_wires([j1_out, (101.60, j1_out[1]), (101.60, u1_d2[1]), u1_d2])
        self.add_label("RADAR_OUT", 111.76, u1_d2[1], justify="left bottom")

        # 2) D6 (pin 9 at (132.08, 96.52)) <-> R1 right pin (67.31, 154.94)
        u1_d6 = u1["9"][0][:2]
        self.add_wires([(67.31, 154.94), (101.60, 154.94), (101.60, u1_d6[1]), u1_d6])
        self.add_label("LED_DIN_MCU", 109.22, u1_d6[1], justify="left bottom")

        # ==============================================================
        # SECTION 4: BME680 6-Pin I2C Module (J2: VCC, GND, SCL, SDA, SDO, CS)
        # ==============================================================
        # J2 at (236.22, 53.34), rot=180 -> pins face LEFT at x=231.14
        # Pin 6 (top):    (231.14, 45.72) -> CS (+3V3 = I2C mode)
        # Pin 5:          (231.14, 48.26) -> SDO (GND = I2C addr 0x76)
        # Pin 4:          (231.14, 50.80) -> SDA -> Nano A4
        # Pin 3:          (231.14, 53.34) -> SCL -> Nano A5
        # Pin 2:          (231.14, 55.88) -> GND
        # Pin 1 (bottom): (231.14, 58.42) -> VCC (+3V3)
        j2 = self.place_symbol(
            "Connector:Conn_01x06_Pin",
            "J2",
            "BME680_6PIN",
            236.22,
            53.34,
            rot=180,
            ref_pos=(236.22, 40.64, 0),
            val_pos=(236.22, 64.77, 0),
            footprint="Connector_PinHeader_2.54mm:PinHeader_1x06_P2.54mm_Vertical",
        )
        self.add_text("6: CS (+3V3 = I2C)", 240.03, 46.36, size=1.27, justify="left bottom")
        self.add_text("5: SDO (GND = 0x76)", 240.03, 48.90, size=1.27, justify="left bottom")
        self.add_text("4: SDA -> A4", 240.03, 51.44, size=1.27, justify="left bottom")
        self.add_text("3: SCL -> A5", 240.03, 53.98, size=1.27, justify="left bottom")
        self.add_text("2: GND", 240.03, 56.52, size=1.27, justify="left bottom")
        self.add_text("1: VCC (3.3V)", 240.03, 59.06, size=1.27, justify="left bottom")

        j2_cs = j2["6"][0][:2]   # (231.14, 45.72)
        j2_sdo = j2["5"][0][:2]  # (231.14, 48.26)
        j2_sda = j2["4"][0][:2]  # (231.14, 50.80)
        j2_scl = j2["3"][0][:2]  # (231.14, 53.34)
        j2_gnd = j2["2"][0][:2]  # (231.14, 55.88)
        j2_vcc = j2["1"][0][:2]  # (231.14, 58.42)

        # Point-to-point Right Wires (ZERO crossings!):
        u1_a4 = u1["23"][0][:2]  # (157.48, 106.68)
        u1_a5 = u1["24"][0][:2]  # (157.48, 109.22)
        self.add_wires([u1_a4, (185.42, u1_a4[1]), (185.42, j2_sda[1]), j2_sda])
        self.add_label("I2C_SDA", 167.64, u1_a4[1], justify="left bottom")

        self.add_wires([u1_a5, (189.23, u1_a5[1]), (189.23, j2_scl[1]), j2_scl])
        self.add_label("I2C_SCL", 167.64, u1_a5[1], justify="left bottom")

        # J2 Pin 6 (CS +3V3) -> left to 215.90, up to 35.56 -> +3V3
        self.add_wires([j2_cs, (215.90, j2_cs[1]), (215.90, 35.56)])
        self.add_power("+3V3", 215.90, 35.56)

        # J2 Pin 5 (SDO GND) -> left to 205.74, up to 38.10 -> GND (inverted rot=180 so stem points down)
        self.add_wires([j2_sdo, (205.74, j2_sdo[1]), (205.74, 38.10)])
        self.add_power("GND", 205.74, 38.10, rot=180)

        # J2 Pin 2 (GND) -> left to 205.74, down to 76.20 -> GND
        self.add_wires([j2_gnd, (205.74, j2_gnd[1]), (205.74, 76.20)])
        self.add_power("GND", 205.74, 76.20)

        # J2 Pin 1 (VCC +3V3) -> left to 220.98, down to 73.66, left to 215.90, up to 68.58 -> +3V3
        self.add_wires([j2_vcc, (220.98, j2_vcc[1]), (220.98, 73.66), (215.90, 73.66), (215.90, 68.58)])
        self.add_power("+3V3", 215.90, 68.58)

        # C3 100nF decoupling across +3V3 / GND cleanly to the right
        self.place_symbol(
            "Device:C",
            "C3",
            "100nF",
            259.08,
            78.74,
            ref_pos=(264.16, 77.47, 0),
            val_pos=(264.16, 81.28, 0),
            footprint="Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P2.50mm",
        )
        self.add_wire(259.08, 74.93, 259.08, 71.12)
        self.add_power("+3V3", 259.08, 71.12)
        self.add_wire(259.08, 82.55, 259.08, 86.36)
        self.add_power("GND", 259.08, 86.36)

        self.add_text(
            "SDO->GND sets I2C 0x76; CS->3V3 enables I2C.\nKeep BME680 at right edge (Col 23) away from heat.",
            195.58,
            101.60,
            size=1.22,
            justify="left bottom",
        )

        # Mark all unused Arduino Nano pins as no-connect
        used_u1 = {"4", "5", "9", "17", "23", "24", "27", "29"}
        for pnum, plist in u1.items():
            if pnum not in used_u1:
                for wx, wy, _, _, _ in plist:
                    self.add_no_connect(wx, wy)

        self.add_text(
            "D0/RX & D1/TX kept free for USB Serial (115200 baud).\nPower supplied via Arduino Nano USB cable.",
            109.22,
            149.86,
            size=1.27,
            justify="left bottom",
        )

        # ==============================================================
        # SECTION 5: WIRING & HOST SUMMARY (above Title Block y=158)
        # ==============================================================
        summary = (
            "3x7 cm PERFBOARD (24x10 HOLES) -> MODULES:\n"
            "  • BME680:   VCC,CS->3V3 | GND,SDO->GND | SCL->A5 | SDA->A4\n"
            "  • LD2410C:  VCC->5V     | GND->GND     | OUT->D2 | TX/RX NC\n"
            "  • LED Out:  DIN->330R->D6 | Common GND -> External 5V PSU GND\n\n"
            "USB & HOST:\n"
            "  • Nano USB  -> Mac (115200 baud JSON, 3 s cadence)\n"
            "  • PCB File  -> hardware/dona-wiring.kicad_pcb"
        )
        self.add_text(summary, 196.85, 147.32, size=1.22, justify="left bottom")

        lib_sym_txt = "\n".join(self.lib_blocks[f"{l}:{n}"] for l, n in self.lib_specs)
        body_txt = "\n".join(self.elements)
        return f"""(kicad_sch
\t(version 20250114)
\t(generator "eeschema")
\t(generator_version "10.0")
\t(uuid "{ROOT_UUID}")
\t(paper "A4")
\t(title_block
\t\t(title "Dona Care Station - Arduino Nano + 3x7 Perfboard")
\t\t(date "2026-12-10")
\t\t(rev "v2.0")
\t\t(company "Dona Smart Home Assistant (Reachy Mini + Mac)")
\t\t(comment 1 "BME680 6-Pin I2C (A4/A5 @ 3.3V) + HLK-LD2410C Radar (D2 @ 5V)")
\t\t(comment 2 "External-5V WS2812B LED Out (J3: DIN via 330R -> D6, Common GND)")
\t\t(comment 3 "3x7 cm Perfboard PCB: hardware/dona-wiring.kicad_pcb")
\t)
\t(lib_symbols
{lib_sym_txt}
\t)
{body_txt}
\t(sheet_instances
\t\t(path "/"
\t\t\t(page "1")
\t\t)
\t)
\t(embedded_fonts no)
)
"""


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    builder = WiringSchematicBuilder()
    sch_text = builder.build()
    sch_path = os.path.join(OUT_DIR, f"{PROJ_NAME}.kicad_sch")
    with open(sch_path, "w", encoding="utf-8") as f:
        f.write(sch_text)

    pro_path = os.path.join(OUT_DIR, f"{PROJ_NAME}.kicad_pro")
    pro_data = {
        "meta": {"filename": f"{PROJ_NAME}.kicad_pro", "version": 1},
        "schematic": {
            "meta": {"version": 1},
            "erc": {"meta": {"version": 1}, "rule_severities": {}},
        },
        "sheets": [[ROOT_UUID, "Root"]],
    }
    with open(pro_path, "w", encoding="utf-8") as f:
        json.dump(pro_data, f, indent=2)

    print("Wrote:", sch_path)
    print("Wrote:", pro_path)


if __name__ == "__main__":
    main()
