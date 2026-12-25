"""Use a (tr)uSDX with one USB cable: CAT and audio over its serial port.

The radio can send audio as 8-bit samples between CAT commands (firmware 2.00t or later).
This gives JS8Call what it expects instead: a serial port at PTY_LINK that behaves like the
radio's CAT port, and two sound devices named RX_NAME and TX_NAME.

    python -m hamtastic.trusdx [--port DEVICE] [--config config.toml]

It must run in the same desktop session as JS8Call, to share its sound system. Protocol:
https://dl2man.de/5-trusdx-details/, with thanks to PE1NNZ, DL2MAN and SQ3SWF.
"""
import argparse
import logging
import os
import pty
import re
import select
import signal
import subprocess
import sys
import threading
import time
import tomllib
import tty
from pathlib import Path

import serial

log = logging.getLogger("trusdx")

BAUD = 115200
RX_RATE = 7825
TX_RATE = 11520        # exactly what 115200 baud can carry
SILENCE = 0x80
MAX_TX_BACKLOG = TX_RATE // 5
MAX_TRANSMIT = 60      # JS8's longest transmission is under 30 seconds
REFRESH_SECONDS = 15   # how often to notice the radio's own tuning knob
RX_NAME, TX_NAME = "truSDX_receive", "truSDX_transmit"
RX_DEVICE, TX_DEVICE = "trusdx_receive", "trusdx_transmit"
# Hamtastic creates this in the folder both run from while the antenna is wrong for the band.
HOLD_FILE = Path("antenna.hold")
PTY_LINK = Path(f"/run/user/{os.getuid()}/hamtastic-trusdx")


class StreamParser:
    """Separates the radio's audio ('US' + samples + ';') from its CAT replies."""

    def __init__(self, on_audio, on_reply):
        self.on_audio, self.on_reply = on_audio, on_reply
        self.streaming = False
        self._pending = b""

    def feed(self, data):
        while data:
            if self.streaming:
                audio, end, data = data.partition(b";")
                if audio:
                    self.on_audio(audio)
                self.streaming = not end
                continue
            self._pending += data
            data = b""
            if self._pending.startswith(b"US"):
                self.streaming, data, self._pending = True, self._pending[2:], b""
            elif b";" in self._pending:
                reply, _, data = self._pending.partition(b";")
                self._pending = b""
                if reply:
                    self.on_reply(reply.decode("ascii", "replace"))
            elif len(self._pending) > 64:   # joined part way through some audio
                self._pending = b""


class Radio:
    """Owns the serial port, and answers JS8Call's CAT queries from memory.

    Every command interrupts the audio, so queries don't go to the radio.
    """

    def __init__(self, port, play):
        self.port = port
        self.play = play
        self.frequency = 7078000
        self.mode = "2"
        self.transmitting = False
        self.last_audio = time.monotonic()
        self._chosen = False   # whether JS8Call has set the frequency
        self._tx_since = 0
        self._last_refresh = 0
        self._serial = None
        self._lock = threading.RLock()
        self._parser = StreamParser(self._audio, self._reply)

    def open(self):
        device = serial.Serial(baudrate=BAUD, timeout=0.1, write_timeout=2)
        device.port = self.port
        device.dtr, device.rts = True, False
        device.open()
        time.sleep(3)   # opening the port can restart the radio
        device.reset_input_buffer()
        with self._lock:
            self._serial = device
            # First stop any transmission left over from a crash.
            self._write(b";RX;MD2;")
            if self._chosen:
                self._write(f"FA{self.frequency:011d};".encode())
            self._write(b"UA2;")
        self.last_audio = time.monotonic()
        self._last_refresh = 0

    def close(self):
        with self._lock:
            device, self._serial = self._serial, None
            self.transmitting = False
            if device:
                try:
                    device.write(b";RX;UA0;")
                    device.flush()
                except (OSError, serial.SerialException):
                    pass
                device.close()

    def _write(self, data):
        with self._lock:
            if self._serial is None:
                raise serial.SerialException("not open")
            self._serial.write(data)

    def _audio(self, data):
        self.last_audio = time.monotonic()
        self.play(data)

    def _reply(self, reply):
        if match := re.fullmatch(r"FA(\d{11})", reply):
            self.frequency = int(match[1])
        elif match := re.fullmatch(r"MD([1-9])", reply):
            self.mode = match[1]

    def read(self):
        """Handle whatever the radio has sent. Raises if it's gone."""
        device = self._serial
        self._parser.feed(device.read(max(1, min(device.in_waiting, 4096))))
        now = time.monotonic()
        if self.transmitting:
            if now - self._tx_since > MAX_TRANSMIT:
                log.error("Transmitting for over %s seconds, stopping", MAX_TRANSMIT)
                self.receive()
        elif now - self.last_audio > 10:
            raise serial.SerialException("no audio from the radio; is its firmware 2.00t or later?")
        elif now - self._last_refresh > REFRESH_SECONDS:
            self._last_refresh = now
            self._write(b";FA;MD;")

    def transmit(self):
        if HOLD_FILE.exists():
            log.warning("Not transmitting: the antenna is not set for this band")
            return
        with self._lock:
            if not self.transmitting:
                self._write(b";TX0;US")
                self._tx_since = time.monotonic()
                self.transmitting = True

    def receive(self):
        with self._lock:
            self.transmitting = False
            self._write(b";RX;")
            self.last_audio = self._last_refresh = time.monotonic()

    def send_audio(self, samples):
        with self._lock:
            # Too far behind: skip a little rather than run late.
            if self.transmitting and self._serial.out_waiting < MAX_TX_BACKLOG:
                self._write(samples.replace(b";", b":"))

    def command(self, text):
        """Act on one CAT command from JS8Call and return the reply, if there is one."""
        name, value = text[:2], text[2:]
        if name == "FA" and value.isdigit():
            self.frequency, self._chosen = int(value), True
            self._set(text)
        elif name == "MD" and value.isdigit():
            self.mode = value[:1]
            self._set(text)
        elif text in ("TX", "TX0", "TX1"):
            self.transmit()
        elif name == "RX":
            self.receive()
        elif text in ("FA", "FB"):
            return f"{text}{self.frequency:011d};"
        elif text == "MD":
            return f"MD{self.mode};"
        elif text == "IF":
            return (f"IF{self.frequency:011d}     +000000000{int(self.transmitting)}{self.mode}0000000;")
        elif text in ("ID", "PS", "AI", "FR", "FT", "XT", "VX"):
            return {"ID": "ID020", "PS": "PS1"}.get(text, text + "0") + ";"
        elif name not in ("AI", "PS", "FR", "FT", "XT", "FB"):
            return "?;"
        return ""

    def _set(self, text):
        # While the radio is starting up, open() sends the frequency instead.
        if self._serial and not self.transmitting:
            self._write(f";{text};".encode())


class Audio:
    """Virtual sound devices, and the audio moving through them."""

    def __init__(self, on_transmit_audio):
        self.on_transmit_audio = on_transmit_audio
        self._player = None

    @staticmethod
    def create_devices():
        """Make the devices JS8Call uses. They stay until the desktop session ends."""
        def pactl(*args):
            return subprocess.run(["pactl", *args], capture_output=True, text=True, check=True, timeout=10).stdout

        def names(kind):
            return {line.split("\t")[1] for line in pactl("list", "short", kind).splitlines()}

        for device, label in ((RX_DEVICE + "_input", RX_NAME + "_internal"), (TX_DEVICE, TX_NAME)):
            if device not in names("sinks"):
                pactl("load-module", "module-null-sink", f"sink_name={device}",
                      f"sink_properties=device.description={label}")
            pactl("set-sink-volume", device, "100%")
        if RX_DEVICE not in names("sources"):
            pactl("load-module", "module-remap-source", f"master={RX_DEVICE}_input.monitor",
                  f"source_name={RX_DEVICE}", f"source_properties=device.description={RX_NAME}")

    def start(self):
        threading.Thread(target=self._record, daemon=True).start()

    def _record(self):
        while True:
            recorder = subprocess.Popen(
                ["parec", "--raw", f"--device={TX_DEVICE}.monitor", "--format=u8", f"--rate={TX_RATE}",
                 "--channels=1", "--latency-msec=30", "--client-name=truSDX"], stdout=subprocess.PIPE, bufsize=0)
            while data := recorder.stdout.read(576):   # up to 50 ms
                self.on_transmit_audio(data)
            recorder.wait()
            time.sleep(2)

    def play(self, samples):
        if self._player is None or self._player.poll() is not None:
            self._player = subprocess.Popen(
                ["pacat", "--playback", "--raw", f"--device={RX_DEVICE}_input", "--format=u8", f"--rate={RX_RATE}",
                 "--channels=1", "--latency-msec=200", "--client-name=truSDX"], stdin=subprocess.PIPE, bufsize=0)
            os.set_blocking(self._player.stdin.fileno(), False)
        try:
            self._player.stdin.write(samples)
        except BrokenPipeError:
            self._player = None


def serve_cat(radio, link=PTY_LINK):
    """Give JS8Call a serial port, and answer what it asks."""
    master, slave = pty.openpty()   # keeping both ends open lets JS8Call come and go
    tty.setraw(slave)
    link.unlink(missing_ok=True)
    link.symlink_to(os.ttyname(slave))
    pending = b""
    while True:
        if not select.select([master], [], [], 5)[0]:
            continue
        *commands, pending = (pending + os.read(master, 1024)).split(b";")
        for command in commands:
            try:
                reply = radio.command(command.decode("ascii", "replace").strip())
            except (OSError, serial.SerialException):
                reply = "?;"
            if reply:
                os.write(master, reply.encode())


def main():
    parser = argparse.ArgumentParser(prog="hamtastic.trusdx")
    parser.add_argument("--port", default="")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    port = args.port
    if not port and args.config.exists():
        with args.config.open("rb") as f:
            port = tomllib.load(f).get("trusdx", {}).get("port", "")
    if not port:
        parser.error("give the radio's --port, or set it under [trusdx] in config.toml")

    audio = Audio(lambda samples: transmit_audio(samples))
    radio = Radio(port, audio.play)

    def transmit_audio(samples):
        try:
            radio.send_audio(samples)
        except (OSError, serial.SerialException, AttributeError) as e:
            log.warning("Could not send audio to the radio: %s", e)

    def stop(*_):
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    audio.create_devices()
    audio.start()
    threading.Thread(target=serve_cat, args=(radio,), daemon=True).start()
    try:
        while True:
            try:
                radio.open()
                log.info("Connected to the (tr)uSDX on %s", port)
                while True:
                    radio.read()
            except (OSError, serial.SerialException) as e:
                log.warning("(tr)uSDX: %s", e)
                radio.close()
                time.sleep(5)
    finally:
        radio.close()


if __name__ == "__main__":
    main()
