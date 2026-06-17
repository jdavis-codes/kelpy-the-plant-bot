"""Pin inspection utilities for CircuitPython.

Usage:
    import pins
    pins.list_all()       # Print all available pins
    pins.list_touch()     # Print touch-capable pins
    pins.list_pwm()       # Print PWM-capable pins
"""

import board
import microcontroller
from microcontroller import Pin


def _get_pin_names():
    """Get all unique Pin objects from the board module."""
    seen = []
    for name in dir(board):
        obj = getattr(board, name)
        if isinstance(obj, Pin) and obj not in seen:
            seen.append((name, obj))
    return seen


def _get_mcu_name(pin_obj):
    """Return the microcontroller pin name (e.g. GPIO5, PA18) for a Pin object."""
    for mcu_name in dir(microcontroller.pin):
        mcu_pin = getattr(microcontroller.pin, mcu_name)
        if mcu_pin is pin_obj:
            return mcu_name
    return "?"


def list_all():
    """Print every available pin on the board with its MCU pin name."""
    print("── All board pins ──")
    for name, pin_obj in _get_pin_names():
        mcu = _get_mcu_name(pin_obj)
        print(f"   {name:10s} → {mcu}")


def list_touch():
    """Probe each pin for capacitive touch capability."""
    import touchio

    print("── Touch-capable pins ──")
    for name, pin_obj in _get_pin_names():
        try:
            t = touchio.TouchIn(pin_obj)
            t.deinit()
            mcu = _get_mcu_name(pin_obj)
            print(f"✅ {name:10s} → {mcu}")
        except (ValueError, TypeError):
            mcu = _get_mcu_name(pin_obj)
            print(f"❌ {name:10s} → {mcu}")


def list_pwm():
    """Probe each pin for PWM output capability."""
    import pwmio

    print("── PWM-capable pins ──")
    for name, pin_obj in _get_pin_names():
        try:
            p = pwmio.PWMOut(pin_obj, frequency=500, duty_cycle=0)
            p.deinit()
            mcu = _get_mcu_name(pin_obj)
            print(f"✅ {name:10s} → {mcu}")
        except (ValueError, TypeError, RuntimeError):
            pass
            mcu = _get_mcu_name(pin_obj)
            print(f"❌ {name:10s} → {mcu}")


def list_analog():
    """Probe each pin for analog input capability."""
    import analogio

    print("── Analog-capable pins ──")
    for name, pin_obj in _get_pin_names():
        try:
            a = analogio.AnalogIn(pin_obj)
            a.deinit()
            mcu = _get_mcu_name(pin_obj)
            print(f"✅ {name:10s} → {mcu}")
        except (ValueError, TypeError):
            mcu = _get_mcu_name(pin_obj)
            print(f"❌ {name:10s} → {mcu}")


def probe_all():
    """Run all capability probes."""
    list_all()
    print()
    # list_touch()
    # print()
    list_pwm()
    print()
    list_analog()
    print() 


if __name__ == "__main__":
    probe_all()
