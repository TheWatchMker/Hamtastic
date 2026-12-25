"""Decides what gets relayed, and sends the queue."""
import logging
import re
import threading
import time
from collections import deque

from .links import LinkDown, SendFailed

log = logging.getLogger("hamtastic")

CALLSIGN = re.compile(r"(?:[A-Z0-9]{1,4}/)?(?=[A-Z0-9]*[A-Z])[A-Z0-9]{1,3}[0-9][A-Z0-9]{0,3}[A-Z](?:/[A-Z0-9]{1,4})?")
GROUP = re.compile(r"@[A-Z0-9/]{2,}")
# JS8Call commands that carry a person's words. Heartbeats, SNR reports, queries and
# the like are never relayed.
TEXT_COMMANDS = {"", "MSG", ">", "FB", "HW CPY?", "SK", "RR", "QSL?", "QSL", "NO", "YES", "73"}
EXPIRE_SECONDS = 2 * 3600
MESH_GAP = 5  # seconds between mesh messages
MESHES = ("mesh", "meshcore")
NAMES = {"mesh": "Meshtastic", "meshcore": "MeshCore", "js8call": "JS8Call", "fldigi": "FLdigi"}


def is_station(dest):
    return bool(CALLSIGN.fullmatch(dest))


def wanted_khz(settings, now):
    """The dial frequency to be on, or None to leave JS8Call alone. `now` is in seconds."""
    mode = settings["band_mode"]
    if mode == "auto":
        clock = time.strftime("%H:%M", time.gmtime(now))
        start, end = settings["day_start"], settings["day_end"]
        day = start <= clock < end if start <= end else clock >= start or clock < end
        mode = "day" if day else "night"
    return settings.get(f"{mode}_khz")


BANDS = {160: (1800, 2000), 80: (3500, 4000), 60: (5250, 5450), 40: (7000, 7300), 30: (10100, 10150),
         20: (14000, 14350), 17: (18068, 18168), 15: (21000, 21450), 12: (24890, 24990), 10: (28000, 29700)}


def band_name(khz):
    return next((f"{m} m" for m, (low, high) in BANDS.items() if low <= khz <= high), f"{khz} kHz")


def for_hf(text):
    """HF modes carry plain capitals: drop emoji and collapse whitespace."""
    return " ".join(text.encode("ascii", "ignore").decode().upper().split())


class Bridge:
    def __init__(self, store):
        self.store = store
        self.mesh = self.meshcore = self.js8call = self.fldigi = None
        self._hf_sent = deque()
        self._tuned = None
        self._held_for = ""
        self._autoreply_asked = 0
        self.hold_file = None   # while it exists, hamtastic.trusdx refuses to transmit

    def antenna_needed(self):
        """The band the antenna still has to be changed to, or '' if it's ready."""
        settings = self.store.settings()
        khz = wanted_khz(settings, time.time())
        if khz is None or not settings["antenna_by_hand"]:
            return ""
        band = band_name(self._tuned or khz)
        return "" if band == settings["antenna_band"] else band

    def confirm_antenna(self, band):
        if band != self.antenna_needed():
            raise ValueError("The band has changed since then. Check the page and try again.")
        self.store.save_settings({"antenna_band": band})

    def start(self):
        if self.js8call:
            self.js8call.blocked = lambda: bool(self.antenna_needed())
        for link in (self.mesh, self.meshcore, self.js8call, self.fldigi):
            if link:
                link.start()
        jobs = [(self._mesh_worker, name) for name in MESHES] + [(self._hf_worker,), (self._timer,)]
        for job, *args in jobs:
            threading.Thread(target=self._forever, args=(job, *args), daemon=True).start()

    @staticmethod
    def _forever(job, *args):
        while True:
            try:
                job(*args)
            except Exception:
                log.exception("Unexpected error")
            time.sleep(1)

    def callsign(self):
        return self.store.settings()["callsign"] or (self.js8call.callsign if self.js8call else "")

    # -- mesh -> HF ---------------------------------------------------------
    def parse_prefix(self, text):
        """'HF: hello' or 'HF K1ABC: hello' -> (link, dest, text), or None."""
        settings = self.store.settings()
        for link in ("js8call", "fldigi"):
            prefix = settings[f"{link}_prefix"]
            match = prefix and re.fullmatch(
                rf"{re.escape(prefix)}(?:\s+([^\s:]+))?\s*:\s*(.+)", text, re.IGNORECASE | re.DOTALL
            )
            if match:
                return link, (match[1] or "").upper(), match[2]
        return None

    def on_mesh_text(self, source, sender, text, channel):
        """A text from a mesh. Only the channel chosen in Settings may use HF, so a
        private channel's key decides who can transmit."""
        parsed = self.parse_prefix(text)
        ours = channel == self.store.settings()[f"{source}_channel"]
        if parsed is None or not ours:
            if ours:
                self.store.add_incoming(source, sender, "", text, "not relayed", "No HF prefix")
            elif parsed:
                self.store.add_incoming(source, sender, "", text, "not relayed", "Not on the relay channel")
            return
        link, dest, body = parsed
        try:
            self.queue(link, dest, body, sender=sender, automatic=True)
        except ValueError as e:
            self.store.add_incoming(source, sender, dest, text, "not relayed", str(e))
        else:
            self.store.add_incoming(source, sender, dest, text, "relayed")

    def queue(self, link, dest, text, sender="", automatic=False):
        """Queue an outgoing message. Raises ValueError if it can't be sent."""
        if getattr(self, link, None) is None:
            raise ValueError(f"{NAMES[link]} is turned off in config.toml")
        if link in MESHES:
            if not text.strip():
                raise ValueError("The message is empty")
            return self.store.add_outgoing(link, "", text.strip(), sender, automatic)
        settings = self.store.settings()
        dest = (dest or settings["default_to"] or next(iter(settings["groups"]), "")).strip().upper()
        if not dest and link == "js8call":
            raise ValueError("No destination: name a callsign, or set a group in Settings")
        if dest and not (is_station(dest) or GROUP.fullmatch(dest)):
            raise ValueError(f"{dest} is not a callsign or @GROUP")
        body = for_hf(text)
        if not body:
            raise ValueError("Nothing left to send after removing unsupported characters")
        name = for_hf(sender)
        return self.store.add_outgoing(link, dest, f"{body} -{name}" if name else body, sender, automatic)

    # -- HF -> mesh ---------------------------------------------------------
    def _is_for_us(self, to, settings):
        call = self.callsign()
        return bool(call and call in to.split("/")) or to == call != "" or to in settings["groups"]

    def on_directed(self, sender, to, command, text):
        """A complete directed message from JS8Call."""
        settings = self.store.settings()
        call = self.callsign()
        if command == "ACK":
            if call and (to == call or call in to.split("/")):
                message = self.store.awaiting_station(sender, time.time() - 3600)
                if message:
                    self.store.confirm(message["id"], f"Acknowledged by {sender}")
            return
        if command not in TEXT_COMMANDS or not text:
            return
        source = sender if to == call else f"{sender}>{to}"
        self._relay_to_mesh("js8call", sender, to, text, f"{source}: {text}",
                            self._is_for_us(to, settings) or settings["all_traffic"])

    def on_fldigi_line(self, line):
        """FLdigi has no addressing, so look for our callsign or a group in the line."""
        settings = self.store.settings()
        words = set(re.findall(r"@?[A-Z0-9/]+", line.upper()))
        call = self.callsign()
        names = {g for g in settings["groups"]} | {g.lstrip("@") for g in settings["groups"]}
        ours = bool(words & names) or bool(call and call in words)
        if not ours and not settings["all_traffic"]:
            return
        match = re.search(r"\bDE\s+([A-Z0-9/]+)", line.upper())
        sender = match[1] if match and is_station(match[1]) else ""
        self._relay_to_mesh("fldigi", sender, "", line, f"FL: {line}" if not sender else line, True)

    def _relay_to_mesh(self, link, sender, dest, text, relayed_text, wanted):
        # Never hand the mesh something another gateway would send back to HF.
        if wanted and self.parse_prefix(relayed_text):
            relayed_text = f"RX {relayed_text}"
        self.store.add_incoming(link, sender, dest, text, "relayed" if wanted else "not relayed",
                                "" if wanted else "Not to us")
        if wanted:
            for mesh in MESHES:
                if getattr(self, mesh):
                    self.store.add_outgoing(mesh, "", relayed_text, sender, automatic=True)

    # -- sending ------------------------------------------------------------
    def _mesh_worker(self, name="mesh"):
        mesh = getattr(self, name)
        if not mesh or not mesh.connected:
            return
        for message in self.store.next_queued([name])[:1]:
            if not self.store.claim(message["id"]):
                return
            settings = self.store.settings()
            message_id = message["id"]
            self.store.update(message_id, deadline=time.time() + settings["retry_minutes"] * 60)

            def result(ok, detail):
                if ok:
                    self.store.confirm(message_id, detail)
                else:
                    self.store.update(message_id, detail=detail)

            self._attempt(message, lambda: mesh.send(message["text"], settings[f"{name}_channel"], result),
                          "waiting" if mesh.confirms else "sent")
            time.sleep(MESH_GAP)

    def hf_hold(self, message, settings):
        """Why this HF message can't go out right now, or ''."""
        link = getattr(self, message["link"])
        if not settings["hf_enabled"]:
            return "HF transmit is off"
        if band := self.antenna_needed():
            return f"Change the antenna to {band}, then confirm on the dashboard"
        if link is None or not link.connected:
            return "Waiting for " + NAMES[message["link"]]
        if not self.callsign():
            return "Set your callsign first"
        if any(other and other.transmitting for other in (self.js8call, self.fldigi)):
            return "Radio is busy"
        if message["link"] == "js8call" and not self.js8call.autoreply:
            return "Waiting for JS8Call to turn autoreply on"
        if message["automatic"]:
            while self._hf_sent and self._hf_sent[0] < time.monotonic() - 3600:
                self._hf_sent.popleft()
            if len(self._hf_sent) >= settings["hf_per_hour"]:
                return "Hourly limit reached"
        return ""

    def _follow_band(self):
        """Change band when it's due. Tunes once, so the operator can still move it."""
        js8call = self.js8call
        if not js8call or not js8call.connected:
            self._tuned = None
            self._autoreply_asked = 0
            self._hold_antenna()
            return
        khz = wanted_khz(self.store.settings(), time.time())
        if khz is None:
            self._tuned = None
        elif khz != self._tuned and not js8call.transmitting:
            self._tuned = khz
            self._hold_antenna()   # before the radio moves
            js8call.set_frequency(khz * 1000)
            log.info("Changed to %s kHz", khz)
        self._hold_antenna()

    def _hold_antenna(self):
        """Stop everything that can transmit until the antenna matches the band."""
        needed = self.antenna_needed()
        if self.hold_file:
            if needed:
                self.hold_file.touch()
            else:
                self.hold_file.unlink(missing_ok=True)
        if needed != self._held_for:
            self._held_for, self._autoreply_asked = needed, 0
            log.info("HF on hold until the antenna is set for %s" if needed else "Antenna ready%s", needed)
        # JS8Call only sends by itself while autoreply is on. Ask until it says it's done.
        js8call, wanted = self.js8call, not needed
        if js8call and js8call.connected and js8call.autoreply != wanted \
                and time.monotonic() - self._autoreply_asked > 5:
            self._autoreply_asked = time.monotonic()
            js8call.set_autoreply(wanted)

    def _hf_worker(self):
        self._follow_band()   # in this thread, so it can't happen mid-message
        # One worker for both programs, because they share one transmitter.
        for message in self.store.next_queued(["js8call", "fldigi"]):
            settings = self.store.settings()
            hold = self.hf_hold(message, settings)
            if hold:
                if hold != message["detail"]:
                    self.store.update(message["id"], detail=hold)
                continue
            if not self.store.claim(message["id"]):
                continue
            to, text = message["dest"], message["text"]
            if message["link"] == "js8call":
                # MSG makes the other station acknowledge; groups never do.
                station = is_station(to)
                line = f"{to} MSG {text}" if station else f"{to} {text}"
                self._attempt(message, lambda: self.js8call.send(line), "waiting" if station else "sent")
            else:
                # JS8Call identifies the station itself; here it's up to us.
                call = self.callsign()
                line = f"{to} DE {call} {text} DE {call}" if to else f"DE {call} {text} DE {call}"
                self._attempt(message, lambda: self.fldigi.send(line), "sent")
            return

    def _attempt(self, message, send, status):
        message_id = message["id"]
        try:
            send()
        except LinkDown as e:
            self.store.update(message_id, status="queued", tries=message["tries"], detail=str(e))
        except SendFailed as e:
            log.warning("Message %s: %s", message_id, e)
            self.store.update(message_id, status="unconfirmed", detail=str(e))
        except Exception as e:
            log.exception("Message %s failed", message_id)
            self.store.update(message_id, status="unconfirmed", detail=f"Error: {e}")
        else:
            if message["link"] not in MESHES:
                self._hf_sent.append(time.monotonic())
            wait = self.store.settings()["retry_minutes"] * 60
            self.store.finish_sending(message_id, status, time.time() + wait)

    def _timer(self):
        now = time.time()
        self.store.expire_queued(now - EXPIRE_SECONDS)
        for message in self.store.overdue(now):
            if message["tries"] <= self.store.settings()["retries"]:
                self.store.requeue(message["id"], manual=False)
            else:
                self.store.give_up(message["id"], message["detail"] or "No confirmation received")
