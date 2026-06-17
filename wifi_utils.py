"""WiFi connection utilities for CircuitPython.

Usage:
    import wifi_utils
    radio, requests = wifi_utils.connect()
"""

import os
import wifi
import adafruit_connection_manager
import adafruit_requests


def scan_networks(radio=None):
    """Scan visible WiFi networks, sorted by signal strength."""
    if radio is None:
        radio = wifi.radio

    networks = []
    for network in radio.start_scanning_networks():
        networks.append(network)
    radio.stop_scanning_networks()
    networks = sorted(networks, key=lambda net: net.rssi, reverse=True)

    print("── Available networks ──")
    for net in networks:
        print(f"  {net.ssid:30s}  RSSI: {net.rssi}")
    return networks


def reconnect_session(radio=None):
    """Rebuild the adafruit_requests session without reconnecting WiFi.

    Call this when you get socket failures — it creates a fresh session
    using the existing WiFi connection.
    """
    if radio is None:
        radio = wifi.radio
    pool = adafruit_connection_manager.get_radio_socketpool(radio)
    ssl_context = adafruit_connection_manager.get_radio_ssl_context(radio)
    return adafruit_requests.Session(pool, ssl_context)


def connect(radio=None, ssid=None, password=None):
    """Connect to WiFi and return (radio, requests_session).

    Reads SSID/password from settings.toml environment variables
    CIRCUITPY_WIFI_SSID and CIRCUITPY_WIFI_PASSWORD if not provided.
    """
    import ipaddress

    if ssid is None:
        ssid = os.getenv("CIRCUITPY_WIFI_SSID")
    if password is None:
        password = os.getenv("CIRCUITPY_WIFI_PASSWORD")

    print(f"Connecting to {ssid}...")
    try:
        radio.connect(ssid=ssid, password=password)
    except Exception as e:
        print(f"  ❌ Connection failed: {e}")
        return None
    print(f"  IP: {radio.ipv4_address}")

    # Test connectivity
    rssi = radio.ap_info.rssi
    print(f"  RSSI: {rssi}")

    ping_ip = ipaddress.IPv4Address("8.8.8.8")
    ping = radio.ping(ip=ping_ip)
    if ping is None:
        ping = radio.ping(ip=ping_ip)
    if ping is None:
        print("  ⚠️  Ping to 8.8.8.8 failed")
    else:
        print(f"  Ping: {ping * 1000:.0f} ms")

    pool = adafruit_connection_manager.get_radio_socketpool(radio)
    ssl_context = adafruit_connection_manager.get_radio_ssl_context(radio)
    requests = adafruit_requests.Session(pool, ssl_context)

    return requests