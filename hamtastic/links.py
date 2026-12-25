"""Connections to the radios: Meshtastic, MeshCore, JS8Call and FLdigi.

Each link has `connected`, `start()` and a blocking `send()`. A failed send raises
LinkDown (nothing went out, try again later) or SendFailed (don't retry by itself).
"""
import asyncio
import json
import logging
import re
import socket
import threading
import time
import xmlrpc.client

log = logging.getLogger("hamtastic")


class LinkDown(Exception):
    pass


class SendFailed(Exception):
    pass


def split_text(text, limit=200):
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


class MeshLink:
    """A Meshtastic radio on USB."""

    confirms = True
    BROADCAST = 0xFFFFFFFF

    def __init__(self, port, on_text):
        self.port = port
        self.on_text = on_text  # on_text(sender_name, text, channel); channel None = direct
        self.iface = None
        self._lost = threading.Event()

    @property
    def connected(self):
        return self.iface is not None

    def start(self):
        from pubsub import pub

        pub.subscribe(self._receive, "meshtastic.receive.text")
        pub.subscribe(self._connection_lost, "meshtastic.connection.lost")
        threading.Thread(target=self._keep_connected, daemon=True).start()

    def _keep_connected(self):
        while True:
            self._lost.clear()
            self.iface = self._open()
            if self.iface is None:
                time.sleep(5)
                continue
            if self.iface.isConnected.is_set():
                self._lost.wait()
            old, self.iface = self.iface, None
            try:
                old.close()
            except Exception as e:
                log.warning("Error closing the Meshtastic connection: %s", e)

    def _open(self):
        import meshtastic.serial_interface
        import meshtastic.util

        for port in [self.port] if self.port else meshtastic.util.findPorts(True):
            try:
                iface = meshtastic.serial_interface.SerialInterface(devPath=port)
                log.info("Connected to Meshtastic on %s", port)
                return iface
            except Exception as e:
                log.warning("No Meshtastic device on %s: %s", port, e)
        return None

    def _connection_lost(self, interface):
        if interface is self.iface:
            log.warning("Lost the Meshtastic device")
            self._lost.set()

    def _receive(self, packet, interface):
        try:
            my_info = getattr(interface, "myInfo", None)
            if my_info and packet.get("from") == my_info.my_node_num:
                return
            text = packet.get("decoded", {}).get("text", "").strip()
            if text:
                channel = packet.get("channel", 0) if packet.get("to") == self.BROADCAST else None
                self.on_text(self._name(packet.get("fromId"), interface), text, channel)
        except Exception:
            log.exception("Could not process a mesh message")

    @staticmethod
    def _name(node_id, interface):
        user = ((interface.nodes or {}).get(node_id) or {}).get("user", {})
        return user.get("shortName") or str(node_id or "?")[-4:]

    def channels(self):
        iface = self.iface
        if iface is None:
            return []
        return [
            {"index": c.index, "name": c.settings.name or ("Primary" if c.index == 0 else f"Channel {c.index}")}
            for c in iface.localNode.channels or [] if c.role
        ]

    def send(self, text, channel, on_result):
        """Send to everyone. on_result(ok, detail) is called once acks or failures arrive."""
        iface = self.iface
        if iface is None:
            raise LinkDown("Meshtastic is not connected")
        chunks = split_text(text)
        waiting = {"left": len(chunks), "failed": False}
        lock = threading.Lock()

        def onAckNak(packet):  # the library only passes on acks to a function with this name
            reason = packet.get("decoded", {}).get("routing", {}).get("errorReason", "NONE")
            with lock:
                waiting["left"] -= 1
                if reason != "NONE" and not waiting["failed"]:
                    waiting["failed"] = True
                    on_result(False, "No node heard it" if reason == "MAX_RETRANSMIT" else reason)
                elif waiting["left"] == 0 and not waiting["failed"]:
                    on_result(True, "Heard by at least one node")

        for i, chunk in enumerate(chunks):
            if i:
                time.sleep(3)
            try:
                iface.sendText(chunk, wantAck=True, onResponse=onAckNak, channelIndex=channel)
            except Exception as e:
                raise (SendFailed if i else LinkDown)(f"Meshtastic error: {e}") from e


class MeshCoreLink:
    """A MeshCore radio on USB, running the USB companion firmware."""

    confirms = False   # MeshCore doesn't acknowledge channel messages
    MAX_BYTES = 130    # the protocol allows 133

    def __init__(self, port, on_text):
        self.port = port
        self.on_text = on_text
        self.connected = False
        self._radio = None
        self._channels = []
        self._loop = asyncio.new_event_loop()

    def start(self):
        threading.Thread(target=self._loop.run_until_complete, args=(self._run(),), daemon=True).start()

    async def _run(self):
        from meshcore import EventType, MeshCore

        while True:
            radio = None
            try:
                radio = await MeshCore.create_serial(self.port)
                if radio:
                    await self._use(radio, EventType)
            except Exception as e:
                log.warning("MeshCore on %s: %s", self.port, e)
            self.connected, self._radio = False, None
            if radio:
                try:
                    await radio.disconnect()
                except Exception as e:
                    log.warning("Error closing the MeshCore connection: %s", e)
            await asyncio.sleep(5)

    async def _use(self, radio, EventType):
        # The radio keeps messages that arrived while nobody was listening. They may be
        # old, so discard them rather than put them on the air now.
        while (await radio.commands.get_msg()).type not in (EventType.NO_MORE_MSGS, EventType.ERROR):
            pass
        channels = []
        for index in range(40):
            reply = await radio.commands.get_channel(index)
            if reply.type == EventType.ERROR:
                break
            if reply.payload["channel_name"]:
                channels.append({"index": index, "name": reply.payload["channel_name"]})
        self._channels = channels

        async def received(event):
            self.receive(event.payload, (radio.self_info or {}).get("name", ""))

        radio.subscribe(EventType.CHANNEL_MSG_RECV, received)
        await radio.start_auto_message_fetching()
        self._radio, self.connected = radio, True
        log.info("Connected to MeshCore on %s", self.port)
        while radio.is_connected:
            await asyncio.sleep(1)
        log.warning("Lost the MeshCore radio")

    def receive(self, payload, own_name=""):
        """Channel messages arrive as 'Name: text'; there is no other sender field."""
        try:
            name, colon, text = payload["text"].partition(": ")
            if colon and text.strip() and name != own_name:
                self.on_text(name.strip(), text.strip(), payload["channel_idx"])
        except Exception:
            log.exception("Could not process a MeshCore message")

    def channels(self):
        return self._channels if self.connected else []

    def send(self, text, channel, on_result):
        for i, chunk in enumerate(split_text(text, self.MAX_BYTES)):
            if i:
                time.sleep(3)
            radio = self._radio
            if radio is None:
                raise (SendFailed if i else LinkDown)("MeshCore is not connected")
            task = asyncio.run_coroutine_threadsafe(radio.commands.send_chan_msg(channel, chunk), self._loop)
            try:
                reply = task.result(timeout=20)
            except Exception as e:
                task.cancel()
                raise SendFailed(f"MeshCore did not respond: {e or type(e).__name__}") from e
            if reply.is_error():
                raise SendFailed(f"MeshCore refused the message (is channel {channel} set up?)")


class JS8CallLink:
    """JS8Call-improved's TCP API: one JSON object per line."""

    START_TIMEOUT = 120     # JS8Call waits for a time slot before transmitting
    MAX_TRANSMIT = 20 * 60
    COMMAND_GAP = 0.3
    PTT_GAP = 10            # PTT also drops for a few seconds between frames

    def __init__(self, host, port, on_directed):
        self.address = (host, port)
        self.on_directed = on_directed  # on_directed(sender, to, command, text)
        self.callsign = ""
        self.version = ""
        self.dial = 0  # Hz
        self.autoreply = None  # what JS8Call last reported, if it has
        self.blocked = lambda: False  # True while the antenna is wrong for the band
        self.transmitting = False
        self._sock = None
        self._send_lock = threading.Lock()
        self._last_command = 0
        self._events = threading.Condition()
        self._started = self._ended = False
        self._ptt_off_at = None

    @property
    def connected(self):
        return self._sock is not None

    def start(self):
        threading.Thread(target=self._keep_connected, daemon=True).start()

    def _keep_connected(self):
        while True:
            try:
                sock = socket.create_connection(self.address, timeout=10)
            except OSError:
                time.sleep(5)
                continue
            log.info("Connected to JS8Call")
            self._sock = sock
            try:
                self._command("STATION.VERSION")
                self._read(sock)
            except OSError as e:
                log.warning("JS8Call connection error: %s", e)
            finally:
                self._sock = None
                self.transmitting = False
                self.autoreply = None
                sock.close()
            log.warning("Lost JS8Call, reconnecting")
            time.sleep(5)

    def _read(self, sock):
        sock.settimeout(60)
        buffer, silent = b"", 0
        self._command("STATION.GET_CALLSIGN")
        self._command("RIG.GET_FREQ")
        while True:
            try:
                data = sock.recv(65536)
            except TimeoutError:
                silent += 1
                if silent > 2:
                    return
                self._command("STATION.GET_CALLSIGN")
                continue
            if not data:
                return
            silent = 0
            *lines, buffer = (buffer + data).split(b"\n")
            for line in lines:
                if line.strip():
                    try:
                        self._handle(json.loads(line))
                    except Exception:
                        log.exception("Could not process a JS8Call message: %r", line[:300])

    def set_frequency(self, hz):
        self._command("RIG.SET_FREQ", params={"DIAL": hz})

    def set_autoreply(self, on):
        """With autoreply off, JS8Call puts messages in its text box instead of sending them."""
        if on:
            self._command("TX.SET_TEXT")   # leftover text there blocks everything after it
        self._command("STATION.SET_AUTO_REPLY", "true" if on else "false")

    def _command(self, kind, value="", params=None):
        sock = self._sock
        if sock is None:
            raise LinkDown("JS8Call is not connected")
        data = json.dumps({"params": params or {}, "type": kind, "value": value}) + "\n"
        with self._send_lock:
            # JS8Call 3.0.3 can miss a command that arrives right behind another.
            time.sleep(max(0, self._last_command + self.COMMAND_GAP - time.monotonic()))
            sock.sendall(data.encode("utf-8"))
            self._last_command = time.monotonic()

    def _handle(self, message):
        kind = message.get("type")
        params = message.get("params") or {}
        value = message.get("value") or ""
        if kind in ("RIG.FREQ", "STATION.STATUS") and params.get("DIAL"):
            self.dial = int(params["DIAL"])
        if kind == "STATION.CALLSIGN":
            self.callsign = value.strip().upper()
        elif kind == "STATION.SET_AUTO_REPLY":
            self.autoreply = params.get("AUTO_REPLY")
        elif kind == "STATION.VERSION":
            self.version = params.get("VERSION", "")
        elif kind == "RX.DIRECTED":
            sender = params.get("FROM", "").strip().upper()
            to = params.get("TO", "").strip().upper()
            command = params.get("CMD", "").strip()
            self.on_directed(sender, to, command, self._body(value, sender, to, command))
        elif kind in ("RIG.PTT", "TX.START", "TX.END"):
            with self._events:
                if kind == "RIG.PTT":
                    on = value == "on"
                    if on and self.blocked():
                        log.warning("Stopped JS8Call: the antenna is not set for this band")
                        self._command("RIG.TX_HALT")
                    self.transmitting = on
                    self._started = self._started or on
                    self._ptt_off_at = None if on else time.monotonic()
                elif kind == "TX.START":
                    self._started = True
                elif self._started:
                    self._ended = True
                self._events.notify_all()

    @staticmethod
    def _body(value, sender, to, command):
        """Reduce 'TO COMMAND text ♢' to the text. Older versions put 'FROM:' first."""
        text = value.replace("♢", "").strip()
        for part in (f"{sender}:", to):
            if part and text.upper().startswith(part):
                text = text[len(part):].strip()
        if command in ("MSG", ">") and text.upper().startswith(command):
            text = text[len(command):].strip()
        return text

    def send(self, text):
        """Transmit and wait until it has gone out."""
        with self._events:
            self._started = self._ended = False
            self._ptt_off_at = None
        try:
            self._command("TX.SEND_MESSAGE", text)
        except OSError as e:
            raise LinkDown(f"JS8Call error: {e}") from e
        began = time.monotonic()
        with self._events:
            while True:
                now = time.monotonic()
                if self._ended:
                    return
                if self._started and self._ptt_off_at and now - self._ptt_off_at > self.PTT_GAP:
                    return
                if not self._started and now - began > self.START_TIMEOUT:
                    raise SendFailed("JS8Call did not transmit. Is TX on, and its message box empty?")
                if not self.connected:
                    raise SendFailed("Lost JS8Call while sending")
                if now - began > self.MAX_TRANSMIT:
                    raise SendFailed("Transmission took too long")
                self._events.wait(1)


class _TimeoutTransport(xmlrpc.client.Transport):
    def make_connection(self, host):
        connection = super().make_connection(host)
        connection.timeout = 10
        return connection


class FldigiLink:
    """FLdigi's XML-RPC interface."""

    MAX_TRANSMIT = 10 * 60
    LINE_PAUSE = 5  # treat this much silence as the end of a line

    def __init__(self, host, port, on_line):
        self.url = f"http://{host}:{port}/RPC2"
        self.on_line = on_line
        self.connected = False
        self.transmitting = False
        self._line = ""
        self._last_data = 0

    def _proxy(self):
        return xmlrpc.client.ServerProxy(self.url, transport=_TimeoutTransport(), allow_none=True)

    def start(self):
        threading.Thread(target=self._poll, daemon=True).start()

    def _poll(self):
        fldigi = self._proxy()
        while True:
            try:
                data = fldigi.rx.get_data()
                if not self.connected:
                    log.info("Connected to FLdigi")
                self.connected = True
                raw = data.data if isinstance(data, xmlrpc.client.Binary) else str(data or "").encode()
                self.feed(raw.decode("utf-8", errors="replace"))
            except (OSError, xmlrpc.client.Error, xmlrpc.client.ResponseError) as e:
                if self.connected:
                    log.warning("Lost FLdigi: %s", e)
                self.connected = False
                fldigi = self._proxy()
                time.sleep(5)
            except Exception:
                log.exception("Could not process FLdigi text")
            time.sleep(1)

    def feed(self, data):
        """Turn FLdigi's stream of decoded characters into lines."""
        now = time.monotonic()
        if data:
            self._last_data = now
            *lines, self._line = re.split(r"[\r\n]+", self._line + data)
        elif self._line and now - self._last_data > self.LINE_PAUSE:
            lines, self._line = [self._line], ""
        else:
            return
        if len(self._line) > 500:
            lines, self._line = lines + [self._line], ""
        for line in lines:
            line = " ".join("".join(c for c in line if c.isprintable() and c != "\ufffd").split())
            if line:
                self.on_line(line)

    def send(self, text):
        fldigi = self._proxy()
        try:
            if fldigi.main.get_trx_state() != "RX":
                raise LinkDown("FLdigi is busy")
            fldigi.text.clear_tx()
            # ^ starts a control code in FLdigi; ^r returns to receive at the end
            fldigi.text.add_tx("\n" + text.replace("^", "") + "\n^r")
        except (OSError, xmlrpc.client.Error) as e:
            raise LinkDown(f"FLdigi error: {e}") from e
        self.transmitting = True
        try:
            fldigi.main.tx()
            began = time.monotonic()
            time.sleep(2)
            while fldigi.main.get_trx_state() != "RX":
                if time.monotonic() - began > self.MAX_TRANSMIT:
                    fldigi.main.abort()
                    raise SendFailed("Transmission took too long and was stopped")
                time.sleep(1)
        except (OSError, xmlrpc.client.Error) as e:
            raise SendFailed(f"Lost FLdigi while sending: {e}") from e
        finally:
            self.transmitting = False
