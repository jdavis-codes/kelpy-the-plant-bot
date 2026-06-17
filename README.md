# 🌿 Kelpy — CircuitPython Plant Watering Bot

An autonomous plant watering system built on the **Arduino Nano ESP32** running **CircuitPython**. Kelpy monitors soil moisture via capacitive touch sensors, waters automatically when the soil gets dry, logs data to an SD card, and alerts you through a **Telegram bot**.

## Features

- **Automatic watering** — Doses water when soil moisture drops below a threshold, with soak time between doses and a max-dose safety cutoff.
- **LED feedback** — RGB LED breathes red (dry) → green (wet). Blinks blue while pumping and pulses red on error.
- **Telegram alerts** — Get notified when watering starts, fails, or recovers. Commands: `/status`, `/water`.
- **Data logging** — Moisture readings and pump state logged to SD card as CSV.
- **Async architecture** — All tasks (sensor reading, pump control, LED animation, Telegram polling, SD logging) run concurrently via `asyncio`.

## Hardware

| Component | Connection | Notes |
|---|---|---|
| Arduino Nano ESP32 | — | Onboard WiFi, RGB LED, orange LED |
| Capacitive moisture sensor 0 | `A0` | Primary sensor (touch-capable) |
| Capacitive moisture sensor 1 | `A1` | Secondary sensor |
| Capacitive moisture sensor 2 | `A2` | Secondary sensor |
| Capacitive moisture sensor 3 | `A3` | Secondary sensor |
| Relay 1 (pump) | `D3` | Active-low relay for water pump |
| Relay 2 (spare) | `D4` | Active-low relay, unused |
| SD card (SPI) | SPI bus | Logs moisture/pump CSV data |

## Wiring

```
Nano ESP32
├── A0  → Moisture sensor 0 signal
├── A1  → Moisture sensor 1 signal
├── A2  → Moisture sensor 2 signal
├── A3  → Moisture sensor 3 signal
├── D3  → Relay 1 module IN (pump)
├── D4  → Relay 2 module IN (spare)
├── 5V  → Relay module VCC, moisture sensor VCC
└── GND → Relay module GND, moisture sensor GND
```

## File Structure

```
/
├── boot.py            — Mounts filesystem as read/write when D2 is held LOW at boot
├── code.py            — Main application: sensor reading, pump control, LED animation, Telegram, logging
├── telegram_bot.py    — TelegramBot class (session management, alert sending, command polling)
├── wifi_utils.py      — WiFi connection helper and network scanner
├── pins.py            — Pin inspection/probing utilities
├── settings.toml      — WiFi credentials, Telegram bot token, chat ID
├── sd/
│   └── plant_log.csv  — Logged sensor + pump data (timestamp, raw, %, pump, mode)
└── lib/               — CircuitPython libraries
    ├── adafruit_connection_manager.mpy
    ├── adafruit_pixelbuf.mpy
    ├── adafruit_requests.mpy
    ├── adafruit_rgbled.mpy
    ├── adafruit_ticks.mpy
    ├── neopixel.mpy
    └── asyncio/       — CircuitPython asyncio library
```

## Setup

### 1. Flash CircuitPython

Install **CircuitPython 9.x** on your Arduino Nano ESP32:
[https://circuitpython.org/board/arduino_nano_esp32/](https://circuitpython.org/board/arduino_nano_esp32/)

### 2. Install libraries

Copy the contents of the [Adafruit CircuitPython Bundle](https://github.com/adafruit/Adafruit_CircuitPython_Bundle) to the `/lib` folder on the `CIRCUITPY` drive.

Required libraries:
- `adafruit_connection_manager`
- `adafruit_requests`
- `adafruit_rgbled`
- `asyncio` (bundled with CircuitPython 9.x, or download separately)

### 3. Configure settings.toml

Edit `settings.toml` on the `CIRCUITPY` drive:

```toml
CIRCUITPY_WIFI_SSID     = "your-wifi-name"
CIRCUITPY_WIFI_PASSWORD  = "your-wifi-password"
TELEGRAM_BOT_TOKEN       = "your-bot-token"
TELEGRAM_CHAT_ID         = "your-chat-id"       # optional — auto-saved on first /start
```

#### Getting a Telegram bot token

1. Open Telegram and search for [@BotFather](https://t.me/BotFather).
2. Send `/newbot` and follow the prompts.
3. Copy the token it gives you and paste it into `settings.toml` as `TELEGRAM_BOT_TOKEN`.

#### Getting your chat ID

On first boot the bot waits up to 30 seconds for you to send `/start` to your new bot. It then auto-saves your `TELEGRAM_CHAT_ID` into `settings.toml` so you never have to do it again.

### 4. Filesystem write access

The `boot.py` file uses pin **D2** as a write-enable switch:

- **D2 disconnected** (default) → filesystem is **read-only** to CircuitPython (safe).
- **D2 connected to GND at boot** → filesystem is **read-write** (for SD logging).

Connect D2 to GND when you want the SD card and settings.toml to be writable by the running code.

### 5. Copy the files

Copy all `.py` files to the root of the `CIRCUITPY` drive. Create an empty `/sd/plant_log.csv` if needed (the code will write the header if the file doesn't exist).

### 6. Reset the board

The board will connect to WiFi, verify the Telegram bot, and start monitoring moisture. Open the serial console (at **115200 baud**) to see live output.

## How It Works

### Task Architecture

All core logic runs as concurrent `asyncio` tasks:

| Task | Interval | Purpose |
|---|---|---|
| `read_moisture` | 100ms | Sample moisture sensor, update shared state |
| `control_pump` | event-driven | Wait for dry condition, dose water, soak, retry |
| `animate_led` | 40ms (~50fps) | Drive RGB LED: breathe, blink, or fade based on mode |
| `poll_telegram` | 10s | Check for incoming Telegram messages and reply |
| `log_data` | 10s | Append moisture/pump data to SD card CSV |
| `print_status` | 5s | Serial heartbeat line |

### Pumping State Machine

```
idle ──→ pumping ──→ soaking ──→ idle     (soil recovered)
  └──→ pumping ──→ soaking ──→ error      (still dry after MAX_DOSES)
                                      └──→ idle  (moisture recovers)
```

- **DOSE_DURATION_S** — How long the pump runs per dose (default: 3.0s).
- **DOSE_SOAK_S** — Wait after a dose for water to absorb (default: 30.0s).
- **MAX_DOSES** — Max doses per dry event before error (default: 2).

### Calibration

The moisture sensor is mapped from raw touch values to a 0–100% range using two calibration points:

```python
MOISTURE_CAL_0_PCT   = 32000   # raw value at 0% moisture (dry air)
MOISTURE_CAL_100_PCT = 50000   # raw value at 100% moisture (submerged)
MOISTURE_DRY_THRESHOLD_PCT = 20  # below this triggers watering
```

Adjust these values to match your sensor and soil type.

### LED Behavior

| State | Color | Pattern |
|---|---|---|
| Idle (dry soil) | Red-orange | Slow breathing |
| Idle (wet soil) | Green | Fast breathing |
| Pumping | Blue | Fast blink |
| Error | Red | Slow pulsing |
| Network request | White | Steady |

Breathing speed scales between `BREATHE_FREQ_DRY` (3.0 Hz) and `BREATHE_FREQ_WET` (0.2 Hz) based on current moisture percentage.

### Telegram Commands

| Command | Action |
|---|---|
| `/start` | Register this chat for alerts (first-time setup) |
| `/status` | Get current moisture %, mode, and pump state |
| `/water` | Manually trigger a watering cycle |

The bot also sends automatic alerts for:
- 🌵 Dry detection / dose start
- 🚨 Watering failure (MAX_DOSES exhausted)
- ✅ Moisture recovery after failure

## Troubleshooting

**Bot doesn't respond to commands**
Check that `TELEGRAM_CHAT_ID` matches the account you're messaging from. Send `/start` to re-register.

**No moisture readings**
Verify the moisture sensor is connected to `A0`. Check serial output for raw values.

**SD card errors**
The filesystem must be mounted read-write. Connect D2 to GND at boot (see `boot.py`).

**WiFi not connecting**
Double-check `CIRCUITPY_WIFI_SSID` and `CIRCUITPY_WIFI_PASSWORD` in `settings.toml`. The serial output will print available networks on boot.

## License

MIT
