# Dona — Smart Motherlike Home Assistant

**Dona** is a protective, observant tabletop home assistant built for **Reachy Mini**, an **Arduino Nano** sensor node (**BME680** + **HLK-LD2410C mmWave Radar**), a 4-tab **Web Admin Panel**, and a local **STT → LLM → TTS** pipeline supporting both **Apple Silicon macOS (MLX)** and **Windows PC (CUDA)**.

---

## One-Click Install & Launch

- **macOS (Apple Silicon):**
  1. Double-click **`Setup-Dona.command`** *(creates a Python 3.12 `.venv`, installs dependencies, and creates `.env`)*.
  2. Double-click **`Start-Dona.command`** *(opens the Admin Panel at `http://127.0.0.1:8765` and prompts for launch mode `[1-6]`: Voice + Arduino, Voice + Mock, Admin Only, Physical Reachy + Arduino, Reachy 3D Sim + Mock, or Reachy 3D Sim + Live Arduino)*.
- **Windows PC (Windows 10/11 + CUDA GPU):**
  1. Double-click **`Setup-Dona.bat`** *(installs dependencies into `.venv`, creates `.env`, pre-fetches `WoofTTS`, and pulls `qwen3:8b` if Ollama is available)*.
  2. Double-click **`Start-Dona.bat`** *(opens the Admin Panel at `http://127.0.0.1:8765` and prompts for launch mode `[1-5]`: Voice + Arduino, Voice + Mock, Admin Only, Physical Reachy + Arduino, or Reachy 3D Sim + Live Arduino)*.

---

## 1. Architecture Overview

- **Arduino Nano (`arduino/dona_sensor_node/dona_sensor_node.ino`)**
  - Streams **BME680** temperature, humidity, barometric pressure, and raw gas resistance plus **HLK-LD2410C** presence (`OUT` pin) at 1 Hz as newline-delimited JSON over USB Serial (`115200` baud).
  - Accepts optional `M:<mood>\n` commands from the host to drive an optional **WS2812B LED Ring**.
- **KiCad 10 Wiring Diagram (`hardware/`)**
  - Schematic [dona-wiring.kicad_sch](hardware/dona-wiring.kicad_sch), PDF [dona-wiring.pdf](hardware/dona-wiring.pdf), and PNG [dona-wiring.png](hardware/dona-wiring.png).
- **Web Admin Panel (`http://127.0.0.1:8765`)**
  - 4-tab WebSocket control console (**Overview & Chat**, **Audio & Puppet**, **Brain & LLM X-Ray**, **Diagnostics & Export**).
  - Live BME680 telemetry, calibrated IAQ score & smoke detection, mmWave radar presence, automatic Open-Meteo outdoor weather (`WEATHER_CITY=auto`), SVG sparklines, 6 premade simulation scenarios, live TTS/LLM model switching, threshold editor, and CSV/JSON session exports.
- **Alarms, Timers & `.ics` Calendar Sync (`dona/brain/alarms.py`, `dona/sensors/calendar_ics.py`)**
  - Set clock alarms and countdown timers via voice, chat, or the Admin Panel (`"Dona, set an alarm for 07:30"`, `"Dona, set a timer for 5 minutes"`), with synthesized chimes, escalating wake-up prompts, snooze/dismiss controls, and persistent storage (`cache/alarms.json`).
  - Select `.ics` files directly in the Admin Panel (**Select .ics File(s)**) to import upcoming events and `RRULE` recurrences into Dona's punctuality reminders and LLM context.
- **Reachy Mini Control App (`DonaReachyApp`)**
  - Registered via the `reachy_mini_apps` entry point in `pyproject.toml` for integration with **Reachy Mini Control**.
- **Strict Wake-Word Gate & Obsessions**
  - Requires saying **`"Dona"`** before responding (`WAKE_WORD_ENABLED=true`, `WAKE_CONVERSATION_WINDOW_SEC=0.0`), except when dismissing or snoozing a ringing alarm.
  - Hydration reminders are disabled by default (`HYDRATION_ENABLED=false`).
- **Cross-Platform AI Stack (`auto` detection)**
  - **macOS (Apple Silicon)**: `MLXWhisperSTT` + `MLXLocalLLM` (`Qwen3-4B-4bit`, pinned to a dedicated single MLX worker thread) + **`KokoroMLXTTS`** (`mlx-community/Kokoro-82M-bf16`, `bf_isabella`), with `WoofTTS` / macOS `say` options.
  - **Windows (CUDA PC)**: `FasterWhisperSTT` (CUDA) + `OpenAICompatLLM` (Ollama / LM Studio) + **`KokoroOnnxTTS`** / **`WoofTTS`** (CPU/NumPy) / **Windows SAPI**.

---

## 2. Arduino Nano Wiring

| Component | Module Pin | Arduino Nano Pin | Notes |
| :--- | :--- | :--- | :--- |
| **BME680 (I2C)** | `VCC` | `3.3V` | Safer than `5V` unless onboard regulator is confirmed |
| | `GND` | `GND` | Common ground |
| | `SDA` | `A4` | Nano hardware I2C SDA |
| | `SCL` | `A5` | Nano hardware I2C SCL |
| **HLK-LD2410C** | `VCC` | `5V` | Requires 5 V supply |
| | `GND` | `GND` | Common ground |
| | `OUT` | `D2` | Digital HIGH/LOW presence signal (tune via Hi-Link `HLKRadarTool`) |
| **WS2812B LED Ring** *(optional)* | `5V` | `5V` | Set `#define ENABLE_LED_RING 1` in `.ino` |
| | `GND` | `GND` | Common ground |
| | `DIN` | `D6` | Connect via a 330–470 Ω series resistor |

---

## 3. Setup & Running on macOS (Apple Silicon)

```bash
cd dona-assistant
source .venv/bin/activate
```

- **Instant Admin Panel + Sensor Dashboard (no AI model load):**
  ```bash
  python -m dona.main --ui-only --mock-sensors --demo-fast
  ```
  Then open **http://127.0.0.1:8765** in your browser.

- **Full Voice Mode on host microphone/speaker + Admin Panel:**
  ```bash
  python -m dona.main --no-robot --mock-sensors --demo-fast
  ```

- **Reachy Mini 3D Simulation (`--sim`) + Live Arduino Nano:**
  ```bash
  # Terminal 1
  mjpython -m reachy_mini.daemon.app.main --sim

  # Terminal 2
  python -m dona.main --demo-fast --schedule "Bus in 8 min"
  ```

---

## 4. Setup & Running on Windows (CUDA PC)

Dona runs natively on **Windows 10/11**:
1. Install **Python 3.12** and **Ollama** (https://ollama.com), then pull a local model:
   ```powershell
   ollama pull qwen3:8b
   ```
2. Create a virtual environment and install Windows dependencies:
   ```powershell
   cd C:\path\to\dona-assistant
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements-windows.txt
   copy .env.example .env
   ```
3. `LLM_BACKEND=auto`, `STT_BACKEND=auto`, `WEATHER_CITY=auto`, and `SERIAL_PORT=auto` automatically select your **Arduino COM port**, **Ollama (`http://127.0.0.1:11434/v1`)**, and **Faster-Whisper CUDA**.
4. Run Dona and open **http://127.0.0.1:8765**:
   ```powershell
   python -m dona.main --no-robot --demo-fast
   ```

---

## 5. CLI Flags

| Flag | Purpose |
| :--- | :--- |
| `--ui-only` | Start Admin Panel, sensors, weather, and state machine without loading AI models |
| `--port 8765` | Change Admin Panel HTTP/WebSocket port |
| `--no-ui` | Disable Web Admin Panel |
| `--no-robot` | Use host microphone & speaker instead of Reachy Mini |
| `--mock-sensors` | Simulate BME680 + HLK-LD2410C without Arduino connected |
| `--text` | Terminal text chat instead of microphone STT |
| `--demo-fast` | Shorten timers (`15 s` empty-room callout and faster cooldowns) for demos |
| `--no-wake-word` | Respond without requiring the wake word `'Dona'` |
| `--schedule "Class in 5 min"` | Add a punctuality reminder on startup |

---

## 6. Running Tests

```bash
python -m unittest discover -s tests -v
```
