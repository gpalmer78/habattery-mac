#!/usr/bin/env python3
"""
HA Battery Monitor - Stream Deck Plugin (macOS)
Connects to Home Assistant via WebSocket and updates a Stream Deck button
with a color-coded battery level icon.
"""

import sys
import os
import json
import time
import base64
import threading
import argparse
import io
import logging
from PIL import Image, ImageDraw, ImageFont
import websocket

# ── Paths ─────────────────────────────────────────────────────────────────────
_CODE_DIR = os.path.dirname(os.path.abspath(__file__))
_PLUGIN_DIR = os.path.normpath(os.path.join(_CODE_DIR, ".."))

# ── Logging ──────────────────────────────────────────────────────────────────
LOG_PATH = os.path.join(_PLUGIN_DIR, "plugin.log")
logging.basicConfig(
    filename=LOG_PATH,
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

# ── SETTINGS — Edit these, then restart Stream Deck ──────────────────────────
HA_HOST   = "192.168.15.113"                      # Your HA IP or hostname
HA_PORT   = "8123"                               # HA port
HA_TOKEN  = "paste_your_token_here"              # Long-lived access token
HA_ENTITY = "sensor.wireless_1_battery_level"    # Battery entity ID
USE_SSL   = False                                # True if you use HTTPS
# ─────────────────────────────────────────────────────────────────────────────

ACTION_UUID = "com.greg.habattery.battery"
IMGS_DIR = os.path.join(_PLUGIN_DIR, "imgs", "actions", "battery")

def get_color_name(level: int) -> str:
    if level >= 80:   return "green"
    elif level >= 50: return "yellow"
    elif level >= 20: return "orange"
    else:             return "red"

def image_to_base64(path: str) -> str:
    with open(path, "rb") as f:
        data = f.read()
    return "data:image/png;base64," + base64.b64encode(data).decode()

def make_battery_image(level: int, charging: bool) -> str:
    """Generate a 72x72 battery icon with level fill and percentage text."""
    size = 72
    color_map = {
        "green":  (34, 139, 34),
        "yellow": (180, 150, 0),
        "orange": (200, 100, 0),
        "red":    (180, 30, 30),
    }
    color_name = get_color_name(level)
    fill_color = color_map[color_name]

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark background
    draw.rounded_rectangle([0, 0, size-1, size-1], radius=10, fill=(20, 20, 20, 255))

    # Battery body
    bx, by, bw, bh = 10, 14, 42, 22
    draw.rectangle([bx, by, bx+bw, by+bh], outline=(200, 200, 200, 220), width=2)

    # Battery tip
    draw.rectangle([bx+bw+1, by+7, bx+bw+5, by+bh-7], fill=(200, 200, 200, 220))

    # Battery fill
    margin = 3
    max_w = bw - margin*2 - 2
    fill_w = max(0, int(max_w * level / 100))
    if fill_w > 0:
        draw.rectangle([
            bx + margin + 1,
            by + margin,
            bx + margin + fill_w,
            by + bh - margin
        ], fill=(*fill_color, 255))

    # Percentage label
    label = f"{'⚡' if charging else ''}{level}%"
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 15)
    except Exception:
        try:
            font = ImageFont.truetype("/Library/Fonts/Arial Bold.ttf", 15)
        except Exception:
            font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), label, font=font)
    tw = bbox[2] - bbox[0]
    draw.text(((size - tw) // 2, 41), label, font=font, fill=(255, 255, 255, 255))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


# ── Stream Deck WebSocket ─────────────────────────────────────────────────────

class StreamDeckPlugin:
    def __init__(self, port, plugin_uuid, register_event, info):
        self.port = port
        self.plugin_uuid = plugin_uuid
        self.register_event = register_event
        self.info = info
        self.sd_ws = None

        # Track active button contexts and their HA settings
        # context -> {ha_host, ha_port, ha_token, ha_entity, use_ssl}
        self.contexts = {}

        # HA WebSocket per unique HA host
        # key -> HAConnection
        self.ha_connections = {}

    def connect(self):
        url = f"ws://localhost:{self.port}"
        log.info(f"Connecting to Stream Deck at {url}")
        self.sd_ws = websocket.WebSocketApp(
            url,
            on_open=self._on_sd_open,
            on_message=self._on_sd_message,
            on_error=lambda ws, e: log.error(f"SD WS error: {e}"),
            on_close=lambda ws, c, m: log.warning("SD WS closed"),
        )
        self.sd_ws.run_forever()

    def _on_sd_open(self, ws):
        log.info("Connected to Stream Deck, registering plugin")
        ws.send(json.dumps({
            "event": self.register_event,
            "uuid": self.plugin_uuid
        }))

    def _on_sd_message(self, ws, message):
        try:
            data = json.loads(message)
        except Exception:
            return

        event = data.get("event")
        context = data.get("context")

        log.debug(f"SD event: {event}")

        if event == "willAppear":
            settings = data.get("payload", {}).get("settings", {})
            self.contexts[context] = settings
            self._start_ha_for_context(context, settings)

        elif event == "willDisappear":
            if context in self.contexts:
                del self.contexts[context]

        elif event == "didReceiveSettings" or event == "sendToPlugin":
            settings = data.get("payload", {}).get("settings", {})
            if not settings and context in self.contexts:
                # sendToPlugin doesn't carry settings, request them
                self.send_to_sd({"event": "getSettings", "context": context})
                return
            self.contexts[context] = settings
            # Restart HA connection with new settings
            self._start_ha_for_context(context, settings)

    def _start_ha_for_context(self, context, settings=None):
        # Use hardcoded settings from top of file
        ha_host   = HA_HOST
        ha_token  = HA_TOKEN
        ha_entity = HA_ENTITY
        ha_port   = HA_PORT
        use_ssl   = USE_SSL

        if not ha_host or not ha_token or ha_token == "paste_your_token_here" or not ha_entity:
            log.warning("Settings not configured -- edit main.py")
            self._set_title(context, "Edit\nmain.py")
            return

        # Store the resolved entity in the context so update_battery can match
        self.contexts[context] = {"ha_entity": ha_entity}

        conn_key = f"{ha_host}:{ha_port}"

        if conn_key not in self.ha_connections:
            conn = HAConnection(ha_host, ha_port, ha_token, use_ssl, self)
            self.ha_connections[conn_key] = conn
            t = threading.Thread(target=conn.run, daemon=True)
            t.start()

        # Register this context's entity interest
        conn = self.ha_connections[conn_key]
        conn.add_entity_context(ha_entity, context)

    def send_to_sd(self, payload: dict):
        if self.sd_ws:
            try:
                self.sd_ws.send(json.dumps(payload))
            except Exception as e:
                log.error(f"Failed to send to SD: {e}")

    def set_image(self, context: str, image_b64: str):
        self.send_to_sd({
            "event": "setImage",
            "context": context,
            "payload": {
                "image": image_b64,
                "target": 0
            }
        })

    def set_title(self, context: str, title: str):
        self.send_to_sd({
            "event": "setTitle",
            "context": context,
            "payload": {
                "title": title,
                "target": 0
            }
        })

    def _set_title(self, context, title):
        self.set_title(context, title)

    def update_battery(self, entity_id: str, level: int, charging: bool):
        """Called by HAConnection when battery state changes."""
        for context, settings in self.contexts.items():
            if settings.get("ha_entity") == entity_id:
                try:
                    image = make_battery_image(level, charging)
                    self.set_image(context, image)
                    # Clear title so our image shows cleanly
                    self.set_title(context, "")
                    log.info(f"Updated {context}: {entity_id} = {level}%")
                except Exception as e:
                    log.error(f"Error updating button image: {e}")


# ── Home Assistant WebSocket Connection ───────────────────────────────────────

class HAConnection:
    def __init__(self, host, port, token, use_ssl, plugin: StreamDeckPlugin):
        self.host = host
        self.port = port
        self.token = token
        self.use_ssl = use_ssl
        self.plugin = plugin
        self.ws = None
        self.msg_id = 1
        self.authenticated = False
        # entity_id -> set of SD contexts
        self.entity_contexts: dict[str, set] = {}
        self._lock = threading.Lock()

    @property
    def url(self):
        scheme = "wss" if self.use_ssl else "ws"
        return f"{scheme}://{self.host}:{self.port}/api/websocket"

    def add_entity_context(self, entity_id: str, context: str):
        with self._lock:
            if entity_id not in self.entity_contexts:
                self.entity_contexts[entity_id] = set()
            self.entity_contexts[entity_id].add(context)

    def run(self):
        while True:
            try:
                log.info(f"Connecting to HA at {self.url}")
                self.authenticated = False
                self.ws = websocket.WebSocketApp(
                    self.url,
                    on_open=self._on_open,
                    on_message=self._on_message,
                    on_error=lambda ws, e: log.error(f"HA WS error: {e}"),
                    on_close=lambda ws, c, m: log.warning(f"HA WS closed: {m}"),
                )
                self.ws.run_forever()
            except Exception as e:
                log.error(f"HA connection exception: {e}")
            log.info("HA disconnected, retrying in 15s...")
            time.sleep(15)

    def send(self, data: dict):
        if self.ws:
            data["id"] = self.msg_id
            self.msg_id += 1
            self.ws.send(json.dumps(data))

    def _on_open(self, ws):
        log.info("HA WS opened")

    def _on_message(self, ws, message):
        try:
            data = json.loads(message)
        except Exception:
            return

        msg_type = data.get("type")

        if msg_type == "auth_required":
            ws.send(json.dumps({"type": "auth", "access_token": self.token}))

        elif msg_type == "auth_ok":
            log.info("HA authenticated")
            self.authenticated = True
            # Fetch current states
            self.send({"type": "get_states"})

        elif msg_type == "auth_invalid":
            log.error("HA auth failed - check your token")

        elif msg_type == "result" and isinstance(data.get("result"), list):
            # Initial states
            for entity in data["result"]:
                eid = entity.get("entity_id", "")
                with self._lock:
                    if eid in self.entity_contexts:
                        self._process_state(eid, entity)
            # Subscribe to state changes
            self.send({"type": "subscribe_events", "event_type": "state_changed"})

        elif msg_type == "event":
            event_data = data.get("event", {}).get("data", {})
            entity_id = event_data.get("entity_id", "")
            with self._lock:
                if entity_id in self.entity_contexts:
                    new_state = event_data.get("new_state", {})
                    self._process_state(entity_id, new_state)

    def _process_state(self, entity_id: str, state_obj: dict):
        try:
            level = int(float(state_obj.get("state", 0)))
            attrs = state_obj.get("attributes", {})
            battery_state = attrs.get("battery_state", "").lower()
            charging = "charg" in battery_state
            self.plugin.update_battery(entity_id, level, charging)
        except (ValueError, TypeError) as e:
            log.warning(f"Could not parse battery state for {entity_id}: {e}")


# ── Entry Point ───────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("-port", type=int, required=True)
    parser.add_argument("-pluginUUID", required=True)
    parser.add_argument("-registerEvent", required=True)
    parser.add_argument("-info", required=True)
    args = parser.parse_args()

    log.info(f"Plugin starting: port={args.port}, uuid={args.pluginUUID}")

    plugin = StreamDeckPlugin(
        port=args.port,
        plugin_uuid=args.pluginUUID,
        register_event=args.registerEvent,
        info=args.info
    )
    plugin.connect()


if __name__ == "__main__":
    main()
