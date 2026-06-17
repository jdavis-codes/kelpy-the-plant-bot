"""boot.py — set CIRCUITPY writable by CircuitPython for SD logging.
To make CIRCUITPY writable by the computer again, hold D2 to GND at boot,
or just delete/rename this file and reset.
"""
import board
import digitalio
import storage

# Using D2 as the write-enable pin
# Connect D2 to GND at boot → CircuitPython can write to CIRCUITPY
switch = digitalio.DigitalInOut(board.D2)
switch.direction = digitalio.Direction.INPUT
switch.pull = digitalio.Pull.UP



# When switch is False (D2 connected to GND), readonly=False → CircuitPython can write
storage.remount("/", readonly=switch.value)