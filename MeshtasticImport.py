"""Bridge between a Meshtastic radio (USB serial) and Node-RED (HTTP).

Mesh -> Node-RED: every received packet is POSTed to NODE_RED_URL.
Node-RED -> mesh: POST /send_message, POST /set_channel, GET /get_channels.
"""
import logging
import os
import threading
from logging.handlers import RotatingFileHandler

import meshtastic.serial_interface
import meshtastic.util
import requests
from flask import Flask, jsonify, request
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import Message
from pubsub import pub
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

NODE_RED_URL = os.environ.get("NODE_RED_URL", "http://127.0.0.1:1880/meshtastic/receive")
FLASK_HOST = os.environ.get("MESHTASTIC_BRIDGE_HOST", "127.0.0.1")
FLASK_PORT = int(os.environ.get("MESHTASTIC_BRIDGE_PORT", "5000"))
# Set this if anything else (e.g. a CAT cable) is on USB serial, so it isn't probed.
SERIAL_PORT = os.environ.get("MESHTASTIC_PORT")
RECONNECT_SECONDS = 5
MAX_TEXT_BYTES = 200  # Meshtastic rejects payloads over 233 bytes

log = logging.getLogger("meshtastic_bridge")
app = Flask(__name__)
iface = None
connection_lost = threading.Event()

# Retry only when the connection fails. Retrying after Node-RED may already have
# accepted a message could transmit it twice.
http = requests.Session()
http.mount("http://", HTTPAdapter(max_retries=Retry(connect=3, read=0, status=0, backoff_factor=1)))


def to_jsonable(obj):
    """Recursively convert a packet to JSON-serializable types."""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(i) for i in obj]
    if isinstance(obj, bytes):
        return obj.hex()
    if isinstance(obj, Message):
        return MessageToDict(obj)
    return str(obj)


def split_text(text, limit=MAX_TEXT_BYTES):
    """Split text into chunks of at most `limit` UTF-8 bytes, on spaces where possible."""
    chunks = []
    text = text.strip()
    while len(text.encode("utf-8")) > limit:
        head = text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")
        cut = head.rfind(" ")
        if cut <= 0:
            cut = len(head)
        chunks.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        chunks.append(text)
    return chunks


def on_receive(packet, interface):
    """Forward a received mesh packet to Node-RED."""
    try:
        data = {"packet": to_jsonable({k: v for k, v in packet.items() if k != "raw"})}
        log.info("Received packet: %s", data["packet"])
        http.post(NODE_RED_URL, json=data, timeout=10).raise_for_status()
    except requests.RequestException as e:
        log.error("Could not forward packet to Node-RED: %s", e)
    except Exception:
        log.exception("Could not process packet")


def on_connection_lost(interface):
    if interface is iface:
        log.warning("Lost connection to the Meshtastic device")
        connection_lost.set()


def connect_device():
    """Return an open interface, or None if no device answered."""
    ports = [SERIAL_PORT] if SERIAL_PORT else meshtastic.util.findPorts(True)
    for port in ports:
        try:
            log.info("Trying Meshtastic device on %s", port)
            device = meshtastic.serial_interface.SerialInterface(devPath=port)
            log.info("Connected on %s", port)
            return device
        except Exception as e:
            log.error("Failed to connect on %s: %s", port, e)
    log.error("No Meshtastic device found")
    return None


def keep_connected():
    """Connect, and reconnect whenever the device goes away."""
    global iface
    while True:
        connection_lost.clear()
        iface = connect_device()
        if iface is None:
            connection_lost.wait(RECONNECT_SECONDS)
            continue
        connection_lost.wait()
        old, iface = iface, None
        try:
            old.close()
        except Exception as e:
            log.warning("Error closing old connection: %s", e)


def error(message, status):
    return jsonify({"status": "error", "message": message}), status


@app.errorhandler(Exception)
def handle_error(e):
    code = getattr(e, "code", None)
    if isinstance(code, int):  # Flask's own errors: 404, bad JSON, ...
        return error(str(e), code)
    log.exception("Request failed")
    return error(str(e), 500)


@app.post("/send_message")
def send_message():
    content = request.get_json(force=True)
    message = content.get("message")
    if not isinstance(message, str) or not message.strip():
        return error("'message' must be non-empty text", 400)
    device = iface
    if device is None:
        return error("Meshtastic interface not connected", 503)
    destination = content.get("destination") or "^all"
    for chunk in split_text(message):
        device.sendText(chunk, destination)
    log.info("Sent to %s: %s", destination, message)
    return jsonify({"status": "success", "message": "Message sent"})


@app.post("/set_channel")
def set_channel():
    """Rename a channel and optionally change its key.

    psk takes the Meshtastic CLI formats: "default", "random", "base64:...", "0x...".
    Leaving it out (or "none") keeps the current key.
    """
    content = request.get_json(force=True)
    index = content.get("channel_index")
    name = content.get("channel_name")
    psk = content.get("psk")
    if not isinstance(index, int) or not isinstance(name, str):
        return error("'channel_index' (number) and 'channel_name' (text) are required", 400)
    if len(name.encode("utf-8")) > 11:
        return error("'channel_name' can be at most 11 bytes", 400)
    device = iface
    if device is None:
        return error("Meshtastic interface not connected", 503)
    channel = device.localNode.getChannelByChannelIndex(index)
    if channel is None:
        return error(f"No channel {index}", 404)
    if psk and psk.lower() != "none":
        key = meshtastic.util.fromPSK(psk)
        if not isinstance(key, bytes):
            return error("Unrecognized 'psk' format", 400)
        channel.settings.psk = key
    channel.settings.name = name
    device.localNode.writeChannel(index)
    log.info("Updated channel %s", index)
    return jsonify({"status": "success", "message": "Channel settings updated"})


@app.get("/get_channels")
def get_channels():
    """List channels. Encryption keys are deliberately left out."""
    device = iface
    if device is None:
        return error("Meshtastic interface not connected", 503)
    channels = [
        {
            "index": c.index,
            "role": type(c).Role.Name(c.role),
            "settings": {"name": c.settings.name},
        }
        for c in device.localNode.channels or []
    ]
    return jsonify({"status": "success", "channels": channels})


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[
            RotatingFileHandler("meshtastic.log", maxBytes=1_000_000, backupCount=3),
            logging.StreamHandler(),
        ],
    )
    pub.subscribe(on_receive, "meshtastic.receive")
    pub.subscribe(on_connection_lost, "meshtastic.connection.lost")
    threading.Thread(target=keep_connected, daemon=True).start()
    app.run(host=FLASK_HOST, port=FLASK_PORT)


if __name__ == "__main__":
    main()
