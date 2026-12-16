# Dona — Smart Motherlike Home Assistant

**Dona** is a protective, observant tabletop home assistant built for **Reachy Mini**, an **Arduino Nano** sensor node (**BME680** + **HLK-LD2410C mmWave Radar**), a 4-tab **Web Admin Panel**, and a local **STT → LLM → TTS** pipeline supporting both **Apple Silicon macOS (MLX)** and **Windows PC (CUDA)**.

---

## Quick Start — Step-by-Step Installation Guide

Follow these steps **in order**. Do **not** skip Step 1 — the setup script installs Python libraries and AI models, **not** system programs like Python, Git, or Ollama.

### Windows 10 / 11 (Step-by-Step)

> **Before you start:** Make sure you have **~8–10 GB of free disk space** and an internet connection.

#### Step 1 — Install the 3 required programs (Python 3.12, Git, Ollama)
Press the **Windows key**, type **`PowerShell`**, open **Windows PowerShell**, and copy-paste these 3 commands:

```powershell
winget install Python.Python.3.12
winget install Git.Git
winget install Ollama.Ollama
```

*(Prefer manual installers? Download [Python 3.12](https://www.python.org/downloads/) — be sure to check **"Add python.exe to PATH"** — [Git](https://git-scm.com/downloads), and [Ollama](https://ollama.com).)*

> **Important:** After all 3 finish installing, **close PowerShell and open a new PowerShell window** so Windows picks up the newly installed commands.

#### Step 2 — Download Dona to your computer
In the **new** PowerShell window, run:

```powershell
cd Desktop
git clone https://github.com/beratclxn/dona-assistant.git
```

This creates a `dona-assistant` folder on your Desktop. *(Alternatively, click the green **Code → Download ZIP** button on GitHub and extract it.)*

#### Step 3 — Make sure Ollama is running
Look at the bottom-right Windows system tray (near the clock) for the **Ollama** icon.
- If you don't see it, press the **Windows key**, type **`Ollama`**, and click it so it starts in the background.

#### Step 4 — Run the one-click setup script
Open the `dona-assistant` folder and **double-click `Setup-Dona.bat`**.

Wait until it says `Setup complete!` *(usually **10–25 minutes** on first run depending on internet speed)*. It automatically:
1. Creates a Python 3.12 `.venv` and installs all required Python libraries.
2. Creates `.env` with fast Windows speech recognition (`base.en` on CPU).
3. Downloads **Kokoro ONNX** voice files (`models/kokoro-v1.0.onnx` + `models/voices-v1.0.bin`) and **Underdog-Woof** fallback TTS.
4. Saves Ollama VRAM-optimization settings (`OLLAMA_FLASH_ATTENTION`, `OLLAMA_KV_CACHE_TYPE=q8_0`).
5. Downloads the local AI model **`qwen3:8b`** (~5.2 GB).

> **One quick restart after Step 4:** Right-click the **Ollama** icon in the bottom-right system tray → **Quit Ollama**, then open **Ollama** again so the VRAM settings take effect.
>
> **Have a 4 GB VRAM GPU (e.g. RTX 2050)?** After `Setup-Dona.bat` finishes, double-click **`Setup-RTX2050-ReachyApp.bat`** (switches to the lighter `qwen2.5:1.5b` model) and launch with **`Start-Dona-RTX2050.bat`**.

#### Step 5 — Launch Dona!
Double-click **`Start-Dona.bat`**.
- When prompted to choose a mode `[1-6]`:
  - Press **`2`** + **Enter** to test right away with your **PC microphone & speakers** (no Arduino or robot needed).
  - Press **`1`** + **Enter** if you have the **Arduino Nano** sensor node plugged in via USB.
  - Press **`4`**, **`5`**, or **`6`** for **Reachy Mini** (physical robot or 3D simulation).
- The Web Admin Panel opens automatically at **http://127.0.0.1:8765**.
- Say **`"Dona, how is the weather?"`** to talk to her!

*(On the very first launch, Dona downloads the ~140 MB `base.en` Whisper model and pre-generates her 14 Kokoro voice clips — this takes ~15–30 seconds once; every launch after that is fast.)*

#### Optional Hardware Add-Ons *(skip if you don't have these)*
- **Reachy Mini Control App:** Open **Reachy Mini Control** once (Sim or Physical mode), then double-click **`Register-Reachy-App.bat`** so `dona` appears in the Apps tab.
- **Physical Arduino Nano:** Install [Arduino IDE](https://www.arduino.cc/en/software) (and the CH340 USB driver if using a Nano clone) and upload `arduino/dona_sensor_node/dona_sensor_node.ino`.
- **NVIDIA GPU Driver:** Keep your NVIDIA driver updated so Ollama uses your GPU instead of CPU.

---

### macOS (Apple Silicon M1/M2/M3/M4 — Step-by-Step)

*(Ollama is **not** needed on Apple Silicon Macs — Dona runs local LLMs natively via Apple MLX.)*

#### Step 1 — Install Git & Python 3.12 (or `uv`)
Open **Terminal** and run:
```bash
xcode-select --install
brew install python@3.12
```
*(No Homebrew yet? Install it from https://brew.sh, or install `uv` instead.)*

#### Step 2 — Download Dona
```bash
cd ~/Desktop
git clone https://github.com/beratclxn/dona-assistant.git
```

#### Step 3 — Setup & Launch
1. Open the `dona-assistant` folder and **double-click `Setup-Dona.command`** *(installs `espeak-ng`, creates `.venv`, installs MLX + Reachy Mini packages, creates `.env`, and registers with Reachy Mini Control.app if installed)*.
2. **Double-click `Start-Dona.command`**, pick mode **`2`** to test with your Mac microphone & speakers, and open **http://127.0.0.1:8765**.

---

### Quick Troubleshooting
- **`python` opens Microsoft Store or `Setup-Dona.bat` says Python not found:** Install Python 3.12 (Step 1), open a new terminal, and if needed turn off `python.exe` and `python3.exe` under Windows *Settings → Apps → Advanced app settings → App execution aliases*.
- **`Setup-Dona.bat` says `Ollama was not found on PATH`:** Install Ollama (Step 1), start it, open a new PowerShell window, and run `ollama pull qwen3:8b`.
- **Dona ignores you when you speak:** Wake-word mode is enabled by default — say **`"Dona"`** in your sentence (or run with `--no-wake-word`).
- **First startup pauses after `HTTP 200 OK` with a `symlinks` warning:** Completely normal on Windows — it is downloading the Whisper model for the first time; just wait ~20–60 seconds.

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
1. Install **Python 3.12**, **Git**, and **Ollama** (see [Step 1 above](#step-1--install-the-3-required-programs-python-312-git-ollama)), then pull a local model:
   ```powershell
   ollama pull qwen3:8b
   ```
   *(On 4 GB VRAM GPUs like RTX 2050, use `ollama pull qwen2.5:1.5b` or run `Setup-RTX2050-ReachyApp.bat`.)*
2. Create a virtual environment and install Windows dependencies (or simply double-click `Setup-Dona.bat`):
   ```powershell
   cd C:\path\to\dona-assistant
   py -3.12 -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements-windows.txt
   pip install --no-deps -e .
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
