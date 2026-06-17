"""
Telegram Bot for CircuitPython on ESP32 with native WiFi.

Wraps the bot token, requests session, and chat_id into a single
``TelegramBot`` object so the main code doesn't need to track them.

Requires in settings.toml:
    TELEGRAM_BOT_TOKEN = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"

Optionally (auto-saved after /start):
    TELEGRAM_CHAT_ID = "123456789"

Usage:
    bot = TelegramBot(requests)
    if bot.init():
        bot.get_chat_id(timeout=30)
        bot.send_alert("🌱 Waterer online!")
"""

import os
import asyncio

API_URL = "https://api.telegram.org/bot{}"
TOML_PATH = "/settings.toml"


class TelegramBot:
    """A simple Telegram bot that holds its own session, chat_id, and
    update-tracking state."""

    def __init__(self, requests):
        self._requests = requests
        self._first_read = True
        self._update_id = 0
        self._token = os.getenv("TELEGRAM_BOT_TOKEN")
        if self._token is None:
            raise RuntimeError("TELEGRAM_BOT_TOKEN not found in settings.toml")

        # Pre-load chat_id from settings.toml so we skip the /start wait
        self._chat_id = os.getenv("TELEGRAM_CHAT_ID")
        if self._chat_id is not None:
            try:
                self._chat_id = int(self._chat_id)
                print(f"telegram: loaded chat_id={self._chat_id} from settings")
            except ValueError:
                print("telegram: TELEGRAM_CHAT_ID in settings is not an int, ignoring")
                self._chat_id = None

    # -- internal helpers ------------------------------------------------

    def _url(self, path):
        return (API_URL + path).format(self._token)

    @staticmethod
    def _quote(s):
        """Minimal URL-encoder for characters that break HTTP requests
        (newlines, spaces, non-ASCII emoji, etc.)."""
        result = ""
        for c in s:
            if c == "\n":
                result += "%0A"
            elif c == "\r":
                result += "%0D"
            elif c == " ":
                result += "%20"
            elif ord(c) > 127:
                for b in c.encode("utf-8"):
                    result += "%{:02X}".format(b)
            else:
                result += c
        return result

    def _save_chat_id(self, chat_id):
        """Persist *chat_id* into settings.toml so it's available on next
        boot without waiting for /start."""
        try:
            with open(TOML_PATH) as f:
                lines = f.readlines()
        except OSError:
            lines = []

        key = "TELEGRAM_CHAT_ID"
        found = False
        for i, line in enumerate(lines):
            if line.startswith(key + " =") or line.startswith(key + "="):
                lines[i] = f'{key} = "{chat_id}"\n'
                found = True
                break

        if not found:
            lines.append(f'{key} = "{chat_id}"\n')

        try:
            with open(TOML_PATH, "w") as f:
                f.writelines(lines)
            print(f"telegram: saved chat_id to {TOML_PATH}")
        except OSError as exc:
            print(f"telegram: could not save chat_id: {exc}")

    # -- public API ------------------------------------------------------

    @property
    def chat_id(self):
        """The registered chat ID, or None."""
        return self._chat_id

    @property
    def requests(self):
        """The underlying requests session (so code.py can rebuild it)."""
        return self._requests

    @requests.setter
    def requests(self, value):
        self._requests = value

    def init(self):
        """Verify the bot token with Telegram's /getMe. Returns True on
        success."""
        try:
            with self._requests.get(self._url("/getMe")) as r:
                return r.json().get("ok", False)
        except Exception as exc:
            print(f"telegram: init failed: {exc}")
            return False

    def get_chat_id(self, timeout=60):
        """Return the stored chat_id (from settings.toml or /start).

        If already loaded from settings.toml, returns immediately.
        Otherwise blocks until the user sends /start, saves the chat_id
        to settings.toml, then returns it.  Returns None on timeout."""
        if self._chat_id is not None:
            print(f"telegram: using saved chat_id={self._chat_id}")
            return self._chat_id

        import time

        deadline = time.monotonic() + timeout
        print(f"telegram: waiting for /start from you (timeout={timeout}s)…")
        while time.monotonic() < deadline:
            chat_id, text = self.read_message()
            if chat_id is not None:
                if text == "/start":
                    self._chat_id = chat_id
                    self._save_chat_id(chat_id)
                    self.send_alert("🤖 Waterer bot online!")
                    print(f"telegram: registered chat_id={chat_id}")
                    return chat_id
                else:
                    self.send_alert(
                        "Send /start to register this chat for alerts."
                    )
            time.sleep(1)
        print("telegram: get_chat_id timed out")
        return None

    def send_alert(self, text):
        """Send a plain-text message to the registered chat_id.

        Returns True on success, False otherwise.  Silently returns False
        if no chat_id has been registered yet."""
        if self._chat_id is None:
            return False
        try:
            url = self._url(
                f"/sendMessage?chat_id={self._chat_id}&text={self._quote(text)}"
            )
            with self._requests.get(url) as r:
                return r.json().get("ok", False)
        except Exception as exc:
            print(f"telegram: send_alert failed: {exc}")
            return False

    def send_alert_html(self, text):
        """Send an HTML-formatted message (supports <b>, <i>, <code>…)."""
        if self._chat_id is None:
            return False
        try:
            url = self._url(
                f"/sendMessage?chat_id={self._chat_id}&text={self._quote(text)}"
                f"&parse_mode=HTML"
            )
            with self._requests.get(url) as r:
                return r.json().get("ok", False)
        except Exception as exc:
            print(f"telegram: send_alert_html failed: {exc}")
            return False

    def read_message(self):
        """Check for one new message (long-poll with limit=1).

        Returns ``(chat_id, text)`` on success, or ``(None, None)`` when
        there is no new message."""
        url = self._url("/getUpdates?limit=1&allowed_updates=[\"message\"]")
        if not self._first_read:
            url += f"&offset={self._update_id}"

        try:
            with self._requests.get(url) as r:
                data = r.json()
        except Exception as exc:
            print(f"telegram: read_message HTTP error: {exc}")
            return None, None

        if not data.get("ok") or not data.get("result"):
            self._first_read = False
            return None, None

        try:
            result = data["result"][0]
            self._update_id = result["update_id"]
            chat_id = result["message"]["chat"]["id"]
            text = result["message"].get("text", "")
            self._first_read = False
            self._update_id += 1
            return chat_id, text
        except (IndexError, KeyError) as exc:
            print(f"telegram: read_message parse error: {exc}")
            return None, None
