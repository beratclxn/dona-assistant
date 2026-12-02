# Dona — Smart Motherlike Home Assistant

**Dona** is an overprotective, wise, motherlike tabletop assistant built on **Reachy Mini**, an **Arduino Nano** sensor node (**BME680** + **HLK-LD2410C mmWave Radar**), a live **Web Admin Panel**, and a fast local **STT → LLM → TTS** pipeline supporting both **M5 MacBook (MLX)** and **Windows PC (RTX 3060 / CUDA)**.

---

## One-Click Install & Launch

- **Windows PC (RTX 3060 / Windows 10/11):**
  1. Double-click **`Setup-Dona.bat`** *(installs dependencies into `.venv`, creates `.env`, pulls `qwen3:8b` if Ollama is installed)*.
  2. Double-click **`Start-Dona.bat`** *(opens the Admin Panel at `http://127.0.0.1:8765` and launches Dona)*.
- **macOS (M5 MacBook):**
  1. Double-click **`Setup-Dona.command`** *(or run it once if setting up on another Mac)*.
  2. Double-click **`Start-Dona.command`** *(opens the Admin Panel and lets you pick voice, mock, UI-only, physical Reachy, or 3D sim mode)*.

---

## 1. Architecture Overview

- **Arduino Nano (`arduino/dona_sensor_node/dona_sensor_node.ino`)**
  - Streams **BME680** temperature, humidity, barometric pressure, and raw gas resistance + **HLK-LD2410C** room presence (`OUT` pin) at 1 Hz as JSON over USB Serial (`115200` baud).
  - Accepts optional `M:<mood>\n` commands from the host to drive a **WS2812B LED Ring**.
- **KiCad 10 Wiring Diagram (`hardware/`)**
  - Ready-to-open schematic [dona-wiring.kicad_sch](hardware/dona-wiring.kicad_sch), PDF [dona-wiring.pdf](hardware/dona-wiring.pdf), and PNG [dona-wiring.png](hardware/dona-wiring.png).
- **Web Admin Panel (`http://127.0.0.1:8765`)**
  - Real-time WebSocket dashboard showing BME680 temperature/humidity/pressure/gas resistance, calibrated IAQ score & smoke alert, mmWave radar presence, automatic free IP-based outdoor weather (`WEATHER_CITY=auto` + Open-Meteo), live SVG sparklines, 6 premade simulated demo scenarios with an unmistakable simulation warning banner, Dona mood & escalation levels, wake-word controls, schedule reminders, Reachy Mini gesture buttons, live chat, threshold editor, and STT/LLM/TTS latency metrics.
- **Reachy Mini Control App (`DonaReachyApp`)**
  - Registered via `reachy_mini_apps` entry point in `pyproject.toml` so Dona appears directly inside **Reachy Mini Control**.
- **Strict Wake-Word Gate & Obsessions**
  - Requires saying **`"Dona"`** before responding (`WAKE_WORD_ENABLED=true`, `WAKE_CONVERSATION_WINDOW_SEC=0.0`).
  - Hydration reminders are disabled by default (`HYDRATION_ENABLED=false`).
- **Cross-Platform AI Stack (`auto` detection)**
  - **macOS (M5 Apple Silicon)**: `MLXWhisperSTT` + `MLXLocalLLM` (`Qwen3-4B-4bit`) + **`WoofTTS`** (Underdog Woof `LoyalAI/Underdog-Woof`, CPU/numpy-only; optional Kokoro / macOS `say` fallbacks).
  - **Windows (RTX 3060 32 GB PC)**: `FasterWhisperSTT` (CUDA) + `OpenAICompatLLM` (Ollama / LM Studio) + **`WoofTTS`** (optional Kokoro ONNX / Windows SAPI fallbacks).
  - *Voice by Underdog Woof (non-commercial license; see `LoyalAI/Underdog-Woof` NOTICE).*

---

## 2. Arduino Nano Wiring

| Component | Module Pin | Arduino Nano Pin | Notes |
| :--- | :--- | :--- | :--- |
| **BME680 (I2C)** | `VCC` | `3.3V` | Safer than `5V` if unsure about onboard regulator |
| | `GND` | `GND` | Common ground |
| | `SDA` | `A4` | Nano hardware I2C SDA |
| | `SCL` | `A5` | Nano hardware I2C SCL |
| **HLK-LD2410C** | `VCC` | `5V` | Needs 5V supply |
| | `GND` | `GND` | Common ground |
| | `OUT` | `D2` | Digital HIGH/LOW presence signal (tune via Hi-Link `HLKRadarTool` Bluetooth app) |
| **WS2812B LED Ring** *(optional)* | `5V` | `5V` | Set `#define ENABLE_LED_RING 1` in `.ino` |
| | `GND` | `GND` | Common ground |
| | `DIN` | `D6` | Put a 330–470 Ω resistor in series |

---

## 3. Setup & Running on M5 MacBook (macOS)

```bash
cd dona-assistant
source .venv/bin/activate
```

- **Instant Admin Panel + Sensor Dashboard (no LLM/STT load):**
  ```bash
  python -m dona.main --ui-only --mock-sensors --demo-fast
  ```
  Then open **http://127.0.0.1:8765** in your browser.

- **Full Voice Mode on MacBook mic/speaker + Admin Panel:**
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

## 4. Setup & Running on Windows (RTX 3060 PC)

Yes — Dona runs natively on **Windows 10/11**:
1. Install **Python 3.12** and **Ollama** (https://ollama.com) on Windows, then pull your fast GPU model:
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
3. `LLM_BACKEND=auto`, `STT_BACKEND=auto`, `TTS_BACKEND=woof`, `WEATHER_CITY=auto`, and `SERIAL_PORT=auto` automatically select:
   - **Arduino COM port** (`COM3`, `COM4`, etc.)
   - **Ollama (`http://127.0.0.1:11434/v1`)** on your RTX 3060
   - **Faster-Whisper CUDA** for STT
   - **Underdog Woof (`WoofTTS`)** for zero-GPU CPU speech (auto-downloads `LoyalAI/Underdog-Woof` on first run), with optional Kokoro ONNX or **Windows SAPI** fallback!
4. Run Dona and open **http://127.0.0.1:8765**:
   ```powershell
   python -m dona.main --no-robot --demo-fast
   ```

---

## 5. CLI Flags

| Flag | Purpose |
| :--- | :--- |
| `--ui-only` | Start Admin Panel + sensors + weather + state machine instantly without loading AI models |
| `--port 8765` | Change Admin Panel HTTP/WebSocket port |
| `--no-ui` | Disable Web Admin Panel |
| `--no-robot` | Use Mac/Windows mic & speaker instead of Reachy Mini |
| `--mock-sensors` | Simulate BME680 + HLK-LD2410C without Arduino connected |
| `--text` | Terminal text chat instead of microphone STT |
| `--demo-fast` | Shorten timers (`15 s` empty-room callout and faster cooldowns) for demos |
| `--no-wake-word` | Respond without requiring the wake word `'Dona'` |
| `--schedule "Class in 5 min"` | Add punctuality reminder on startup |

---

## 6. Running Tests

```bash
python -m unittest discover -s tests -v
```
