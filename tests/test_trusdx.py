"""Tests for the one-cable (tr)uSDX driver."""
from hamtastic import trusdx


class FakeSerial:
    def __init__(self):
        self.sent, self.out_waiting, self.in_waiting, self.incoming = b"", 0, 0, b""

    def write(self, data):
        self.sent += data

    def read(self, _):
        data, self.incoming = self.incoming, b""
        return data


def radio():
    r = trusdx.Radio("x", lambda data: None)
    r._serial = FakeSerial()
    return r


def test_audio_and_replies_are_separated_however_they_arrive():
    data = b"A;" * 3 + b"UA2;USabc;FA00014078000;USde"
    for size in range(1, len(data) + 1):
        audio, replies = [], []
        parser = trusdx.StreamParser(audio.append, replies.append)
        for i in range(0, len(data), size):
            parser.feed(data[i:i + size])
        assert b"".join(audio) == b"abcde"
        assert replies == ["A"] * 3 + ["UA2", "FA00014078000"]


def test_recovers_when_joining_mid_stream():
    audio = []
    parser = trusdx.StreamParser(audio.append, lambda r: None)
    parser.feed(b"\x80" * 500)
    parser.feed(b"\x81;FA00007078000;USok")
    assert b"".join(audio) == b"ok"


def test_queries_are_answered_without_interrupting_audio():
    r = radio()
    assert r.command("FA") == "FA00007078000;"
    assert r.command("ID") == "ID020;"
    status = r.command("IF")
    assert len(status) == 38 and status[28] == "0" and status[29] == "2"
    assert r._serial.sent == b""
    r.command("FA00014078000")
    assert r._serial.sent == b";FA00014078000;" and r.command("FA") == "FA00014078000;"


def test_transmit_never_sends_a_command_character_as_audio():
    r = radio()
    r.send_audio(b"ignored")
    assert r._serial.sent == b""
    r.command("TX")
    r.command("TX")
    r.send_audio(b"\x3a\x3b\x3c")
    assert r.command("IF")[28] == "1"
    r.command("RX")
    assert r._serial.sent == b";TX0;US\x3a\x3a\x3c;RX;"


def test_stops_a_stuck_transmission():
    r = radio()
    r.transmit()
    r._tx_since -= trusdx.MAX_TRANSMIT + 1
    r.read()
    assert not r.transmitting and r._serial.sent.endswith(b";RX;")


def test_frequency_set_while_radio_starts_is_sent_later(monkeypatch):
    port = FakeSerial()
    port.open = port.reset_input_buffer = lambda: None
    monkeypatch.setattr(trusdx.serial, "Serial", lambda **_: port)
    monkeypatch.setattr(trusdx.time, "sleep", lambda _: None)
    r = trusdx.Radio("x", lambda data: None)
    assert r.command("FA00014078000") == ""
    r.open()
    assert port.sent == b";RX;MD2;FA00014078000;UA2;"


def test_refuses_to_transmit_while_antenna_is_wrong(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = radio()
    trusdx.HOLD_FILE.touch()
    r.command("TX")
    assert not r.transmitting and r._serial.sent == b""
    trusdx.HOLD_FILE.unlink()
    r.command("TX")
    assert r.transmitting
