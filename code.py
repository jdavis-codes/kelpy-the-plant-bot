import math
import time
import asyncio
import board
import digitalio
import touchio

import adafruit_rgbled

import wifi
import wifi_utils
import telegram_bot
import pins

# Probe pin capabilities before any hardware setup — ESP32 touch
# controller can get confused if TouchIn objects are probed after
# real sensors are already initialized.

# pins.probe_all()
# print()

# ── Hardware setup ──
# Nano ESP32 RGB LED is common-anode (active-low) → invert_pwm=True
rgb = adafruit_rgbled.RGBLED(
    board.LED_R, board.LED_G, board.LED_B, invert_pwm=True
)

# Orange LED is not PWM-capable, use digital
ledo = digitalio.DigitalInOut(board.LED)
ledo.direction = digitalio.Direction.OUTPUT
ledo.value = False

relay1 = digitalio.DigitalInOut(board.D3)
relay1.direction = digitalio.Direction.OUTPUT
relay1.value = True   # relays are pulled low to turn on

relay2 = digitalio.DigitalInOut(board.D4)
relay2.direction = digitalio.Direction.OUTPUT
relay2.value = True

moisture_sensor0 = touchio.TouchIn(board.A0)
moisture_sensor1 = touchio.TouchIn(board.A1)
moisture_sensor2 = touchio.TouchIn(board.A2)
moisture_sensor3 = touchio.TouchIn(board.A3)

radio = wifi.radio
requests = wifi_utils.connect(radio=radio)
# uncomment to scan for accesible wifi networks
wifi_utils.scan_networks(radio)

class mode:
    IDLE = 0
    PUMPING = 10
    SOAKING = 20
    ERROR = 30

# Human-readable names for logging/status output.
MODE_NAMES = {
    mode.IDLE: "idle",
    mode.PUMPING: "pumping",
    mode.SOAKING: "soaking",
    mode.ERROR: "error",
}

# ── Shared state ──
class SystemState:
    def __init__(self):
        self.moisture_raw = 0
        self.moisture_pct = 0.0
        self.pump_on = False
        self.mode = mode.IDLE
        self.base_color = (0, 0, 0)   # current animation color, set by animate_led

state = SystemState()

# ── Telegram bot setup ──
bot = telegram_bot.TelegramBot(requests)
if bot.init():
    print("🤖 Telegram bot ready!")
    bot.get_chat_id(timeout=30)
    if bot.chat_id:
        bot.send_alert("🌿 KELPY - plant hydration UP")
        bot.send_alert("COMMANDS: /status  /water")
else:
    print("⚠️ Telegram bot init failed — alerts disabled")

# ── Events for inter-task signaling ──
moisture_sample_ready = asyncio.Event()

# Set by tasks that are about to make a (blocking) network request. The LED
# task fades the LED up to full at its current color and, once done, sets
# led_faded_up so the requester can proceed. This hides the animation stutter
# caused by synchronous HTTP calls behind a deliberate fade.
network_request_pending = asyncio.Event()
led_faded_up = asyncio.Event()

# ── Constants ──
MOISTURE_CAL_0_PCT = 32000
MOISTURE_CAL_100_PCT = 50000

MOISTURE_DRY_THRESHOLD_PCT = 20   # below this = soil is dry, start dosing

SAMPLE_INTERVAL = 0.1            # seconds between moisture reads
LOG_INTERVAL = 10              # seconds between log entries

# ── Dosing tuning ──
# A "dose" is a fixed pump runtime; volume = flow_rate * time, so calibrate
# the delivered volume purely via DOSE_DURATION_S.
DOSE_DURATION_S = 3.0           # pump-on time for one dose
DOSE_SOAK_S = 30.0             # wait after a dose so water can absorb
MAX_DOSES = 2                   # doses per dry event before raising an error

# ── LED animation tuning (data-driven) ──
LED_FRAME_DT = 0.04             # seconds per animation frame (~50 fps)
LED_MAX_BRIGHTNESS = 200        # peak channel value (0-255), caps current draw
LED_FADEUP_S = 0.25             # fade-to-full time before a network request

# Breathing frequency (Hz) mapped from moisture %.
# Wetter soil breathes faster, drier breathes slower.
BREATHE_FREQ_DRY = 3.0            # Hz at 0% moisture
BREATHE_FREQ_WET = 0.2          # Hz at 100% moisture

# Color endpoints (R, G, B) mapped from moisture %.
COLOR_DRY = (255, 100, 10)         # red when dry
COLOR_WET = (0, 255, 0)         # green when wet

# Pumping indicator: blue, blinking.
COLOR_PUMP = (0, 80, 255)       # blue while pumping
COLOR_ERROR = (255, 0, 0)       # red while in error
PUMP_BLINK_FREQ = 3.0           # Hz blink rate while pumping
ERROR_BLINK_FREQ = 1.0          # Hz blink rate while in error

# ── LED animation helpers ──
def lerp(a, b, t):
    """Linear interpolate scalar a->b by t (0-1)."""
    return a + (b - a) * t


def lerp_color(c0, c1, t):
    """Linear interpolate between two (R,G,B) tuples by t (0-1)."""
    return tuple(int(lerp(c0[i], c1[i], t)) for i in range(3))


def map_pct(pct, lo, hi):
    """Map a 0-100 percentage onto the range lo->hi."""
    return lerp(lo, hi, max(0.0, min(1.0, pct / 100.0)))


# ── Task 1: Read moisture sensor ──
async def read_moisture():
    """Samples the moisture sensor periodically."""
    while True:
        state.moisture_raw = moisture_sensor0.raw_value
        print(f"Moisture raw: {state.moisture_raw}")
        # Normalize to 0-100% — calibrate these min/max to your sensor
        state.moisture_pct = max(0, min(100, (state.moisture_raw - MOISTURE_CAL_0_PCT) / (MOISTURE_CAL_100_PCT - MOISTURE_CAL_0_PCT) * 100))
        moisture_sample_ready.set()
        await asyncio.sleep(SAMPLE_INTERVAL)

# ── Pump helpers ──
def set_mode(new_mode, pump_on):
    """Publish pump/LED state. Single-threaded asyncio means these plain
    assignments are atomic; the LED task reads them every frame, so changes
    propagate to the indicator within one frame.
    """
    state.mode = new_mode
    state.pump_on = pump_on


async def _deliver_dose(relay=relay1):
    """Run the pump for one calibrated dose, then stop."""
    relay.value = False            # relay on (active-low)
    set_mode(mode.PUMPING, True)
    print(f"💧 Dosing for {DOSE_DURATION_S}s")
    await asyncio.sleep(DOSE_DURATION_S)
    relay.value = True             # relay off
    set_mode(mode.SOAKING, False)


# ── Task 2: Pump controller (dosing state machine) ──
async def control_pump():
    """Dry soil triggers up to MAX_DOSES watering doses, each followed by a
    soak period. If still dry after the last dose, raise an error.

    States: idle -> pumping -> soaking -> (idle | pumping | error)
    """
    while True:
        # Wait for a fresh sample, then check if we are dry.
        await moisture_sample_ready.wait()
        moisture_sample_ready.clear()

        if state.moisture_pct >= MOISTURE_DRY_THRESHOLD_PCT:
            set_mode(mode.IDLE, False)
            continue

        # Dry event: deliver doses until soil recovers or we hit the limit.
        for dose in range(1, MAX_DOSES + 1):
            dry_msg = f"🌵 Dry detected — starting pump for {DOSE_DURATION_S}s | dose {dose}/{MAX_DOSES}."
            print(dry_msg)
            bot.send_alert(dry_msg)
            await _deliver_dose()

            # Soak so water can reach the sensor before re-checking.
            await asyncio.sleep(DOSE_SOAK_S)

            if state.moisture_pct >= MOISTURE_DRY_THRESHOLD_PCT:
                print(f"✅ Soil recovered after dose {dose}")
                set_mode(mode.IDLE, False)
                break
        else:
            # Loop completed without breaking → still dry after MAX_DOSES.
            relay1.value = True     # ensure pump is off
            set_mode(mode.ERROR, False)
            print(f"🚨 Still dry after {MAX_DOSES} doses — check water/lines!")

            bot.send_alert("🚨 *WATERING FAILED* — soil still dry after "
                           f"{MAX_DOSES} doses. Check water supply & lines.")
            # Latch into the error state: stop watering and hold the red blink
            # so the fault stays visible instead of crashing every task.
            while True:
                await asyncio.sleep(5)
                print("🚨 ERROR: watering failed — manual intervention needed")

                if state.moisture_pct >= MOISTURE_DRY_THRESHOLD_PCT:
                    print("✅ Moisture recovered — exiting error state")

                    bot.send_alert("✅ Moisture recovered — system resuming normal operation.")

                    set_mode(mode.IDLE, False)
                    break

# ── Task 3: Animate LED, following pump/error state immediately ──
async def animate_led():
    """Drive the RGB LED from shared state. The mode is read every frame, so
    switching (e.g. into 'pumping') is reflected within one frame (~20ms).

    - pumping: blue blink
    - error:   red blink
    - idle:    breathe red(dry)->green(wet), speed scales with moisture
    """
    phase = 0.0  # radians; advances every frame, never resets

    while True:

        if network_request_pending.is_set():
            # rgb.color = (10, 10, 10)  # white during network requests
            ledo.value = True  # orange on during network requests
            await asyncio.sleep(LED_FRAME_DT)
            continue
        else:
            ledo.value = False

        cur_mode = state.mode
        pct = state.moisture_pct

        # Pick this frame's color, frequency, and blink pattern from the mode.
        # A blink pattern is (slot_count, on_slots); slots=None means breathe.
        if cur_mode == mode.PUMPING:
            state.base_color = COLOR_PUMP
            freq = PUMP_BLINK_FREQ
            pulses, on_pulses = 2, (0,)            # plain square wave
        elif cur_mode == mode.ERROR:
            state.base_color = COLOR_ERROR
            freq = ERROR_BLINK_FREQ
            pulses, on_pulses = 8, (0, 2, 4)       # 3 short blinks + long pause
        else:  # idle / soaking → breathe based on moisture
            state.base_color = lerp_color(COLOR_DRY, COLOR_WET, pct / 100.0)
            freq = map_pct(pct, BREATHE_FREQ_DRY, BREATHE_FREQ_WET)
            pulses, on_pulses = None, ()           # smooth cosine breathe

        # Advance phase by freq*dt -- shifting freq bends the wave smoothly
        # rather than restarting it, so there is no stutter on mode changes.
        phase += 2 * math.pi * freq * LED_FRAME_DT
        if phase > 2 * math.pi:
            phase -= 2 * math.pi

        # Blink: split the cycle into `pulses` and light the `on_pulses`.
        # Breathe (pulses is None): smooth cosine envelope.
        if pulses:
            bright = 1.0 if (int(phase / (2 * math.pi) * pulses) % pulses) in on_pulses else 0.0
        else:
            bright = (1 - math.cos(phase)) / 2

        scale = bright * (LED_MAX_BRIGHTNESS / 255.0)
        rgb.color = tuple(int(c * scale) for c in state.base_color)

        await asyncio.sleep(LED_FRAME_DT)

# ── Task 4: Log to SD card ──
async def log_data():
    """Periodically writes state to a CSV log on the SD card."""
    log_path = "/sd/plant_log.csv"

    # Write header if file doesn't exist
    try:
        with open(log_path) as f:
            pass
    except OSError:
        with open(log_path, "w") as f:
            f.write("timestamp,moisture_raw,moisture_pct,pump_on,mode\n")

    while True:
        await asyncio.sleep(LOG_INTERVAL)

        ts = time.monotonic()
        row = f"{ts:.0f},{state.moisture_raw},{state.moisture_pct:.1f},{state.pump_on},{MODE_NAMES[state.mode]}\n"

        try:
            with open(log_path, "a") as f:
                f.write(row)
            print(f"📝 Logged: {row.strip()}")
        except OSError as e:
            print(f"⚠️ Log write failed: {e}")

# ── Task 5: Heartbeat (keep-alive status) ──
async def print_status():
    """Prints a status line so you can see everything is alive."""
    while True:
        await asyncio.sleep(5)
        print(
            f"moisture={state.moisture_raw} ({state.moisture_pct:.0f}%) "
            f"pump={'ON' if state.pump_on else 'off'} "
            f"mode={MODE_NAMES[state.mode]} "
            f"led={state.base_color}"
        )

# ── Telegram message handler (invoked by poll_telegram) ──
def _handle_telegram_message(chat_id, text):
    """Process an incoming Telegram command. Return True to stop polling."""
    text = text.strip().lower()
    print(f"📨 TG command: {text}")

    if text == "/start":
        bot.send_alert("🤖 Waterer bot online! Commands: /status, /water")
    elif text == "/status":
        msg = (
            f"💧 Moisture: {state.moisture_pct:.0f}%\n"
            f"⚙️ Mode: {MODE_NAMES[state.mode]}\n"
            f"🚰 Pump: {'ON' if state.pump_on else 'OFF'}"
        )
        bot.send_alert(msg)
    elif text == "/water":
        bot.send_alert("⏳ Starting manual watering cycle…")
        # Fire a dry event by clearing then re-setting the event,
        # so control_pump sees a fresh trigger next time it loops.
        moisture_sample_ready.clear()
        moisture_sample_ready.set()
    else:
        bot.send_alert(f"Unknown command: {text}")
    return False  # keep polling


async def poll_telegram():
    """Poll Telegram for incoming messages when a chat is registered."""
    if not bot.chat_id:
        # No chat registered; sleep forever so gather() doesn't exit.
        while True:
            await asyncio.sleep(3600)

    while True:
        
        if state.mode == mode.PUMPING:
            print("💧 Currently pumping — skipping Telegram poll to avoid stutter")
            await asyncio.sleep(1.0)
            continue
        
        # Ask the LED task to fade up to full, then wait until it has.
        network_request_pending.set()
        await asyncio.sleep(1.0)  # give the LED task a moment to see the pending flag
        print("📡 Polling Telegram for messages...")
        try:
            chat_id, text = bot.read_message()
        except (OSError, RuntimeError) as exc:
            print(f"⚠️ Telegram poll failed: {exc}")
            chat_id, text = None, None

        if chat_id is not None and text is not None:
            _handle_telegram_message(chat_id, text)
            await asyncio.sleep(1.0)  # brief pause after handling a message to avoid back-to-back polls

        # Release the LED back to normal animation.
        network_request_pending.clear()

        await asyncio.sleep(10.0)

# ── Main ──
async def main():

    await asyncio.gather(
        read_moisture(),
        control_pump(),
        animate_led(),
        log_data(),
        print_status(),
        poll_telegram(),
    )

asyncio.run(main())