"""Bridge between JS8Call (TCP API) and Node-RED (HTTP).

HF -> Node-RED: decoded messages are POSTed to NODE_RED_URL.
Node-RED -> HF: POST /send_message queues a transmission in JS8Call.
"""
import logging
import os
import textwrap
import threading
import time
from logging.handlers import RotatingFileHandler

import requests
from flask import Flask, jsonify, request

try:
    import js8net_legacy as js8net
except ImportError:  # installs from before the library was renamed
    import js8net

NODE_RED_URL = os.environ.get("NODE_RED_URL", "http://127.0.0.1:1880/js8call/receive")
FLASK_HOST = os.environ.get("JS8CALL_BRIDGE_HOST", "127.0.0.1")
FLASK_PORT = int(os.environ.get("JS8CALL_BRIDGE_PORT", "5003"))
JS8CALL_HOST = os.environ.get("JS8CALL_HOST", "127.0.0.1")
JS8CALL_PORT = int(os.environ.get("JS8CALL_PORT", "2442"))
# JS8Call also reports RX.ACTIVITY and RX.TEXT: every fragment it decodes, from
# anyone. Forwarding those would flood the mesh.
FORWARD_TYPES = set(os.environ.get("JS8CALL_FORWARD_TYPES", "RX.DIRECTED").split(","))
MAX_MESSAGE_LENGTH = 80
CONNECTION_TIMEOUT = 340  # js8net polls JS8Call every 300 s

log = logging.getLogger("js8call_bridge")
app = Flask(__name__)


def split_message(message):
    """Split a message into transmissions, on spaces where possible."""
    return textwrap.wrap(message, MAX_MESSAGE_LENGTH)


def format_destination(destination):
    """JS8Call's broadcast group is @ALLCALL; accept it without the @ too."""
    destination = (destination or "@ALLCALL").strip().upper()
    return "@ALLCALL" if destination == "ALLCALL" else destination


@app.post("/send_message")
def send_message_route():
    data = request.get_json(force=True)
    message = data.get("message")
    if not isinstance(message, str) or not message.strip():
        return jsonify({"status": "error", "message": "'message' must be non-empty text"}), 400
    destination = format_destination(data.get("destination"))
    for part in split_message(message):
        js8net.send_message(f"{destination} {part}")
        log.info("Queued for %s: %s", destination, part)
    return jsonify({"status": "success", "response": "Message queued"})


def forward(message):
    """Send one JS8Call message to Node-RED, if it's a type we relay."""
    if message.get("type") not in FORWARD_TYPES:
        return
    text = message.get("value", "").replace(js8net.eom, "").strip()
    if not text:
        return
    log.info("Received: %s", text)
    try:
        requests.post(NODE_RED_URL, json={"message": text}, timeout=10).raise_for_status()
    except requests.RequestException as e:
        log.error("Could not forward message to Node-RED: %s", e)


def listen_for_messages():
    started = time.time()
    while True:
        try:
            while not js8net.rx_queue.empty():
                forward(js8net.rx_queue.get())
        except Exception:
            log.exception("Could not process message")
        if time.time() - started > CONNECTION_TIMEOUT and not js8net.alive():
            # js8net can't reconnect by itself; exit so systemd restarts us.
            log.critical("Lost connection to JS8Call, exiting")
            logging.shutdown()
            os._exit(1)
        time.sleep(1)


def connect():
    while True:
        try:
            js8net.start_net(JS8CALL_HOST, JS8CALL_PORT)
            log.info("Connected to JS8Call at %s:%s", JS8CALL_HOST, JS8CALL_PORT)
            return
        except OSError as e:
            log.error("JS8Call not reachable (%s), retrying in 5 s", e)
            time.sleep(5)


def main():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[
            RotatingFileHandler("js8call_interface.log", maxBytes=1_000_000, backupCount=3),
            logging.StreamHandler(),
        ],
    )
    connect()
    threading.Thread(target=listen_for_messages, daemon=True).start()
    app.run(host=FLASK_HOST, port=FLASK_PORT)


if __name__ == "__main__":
    main()
