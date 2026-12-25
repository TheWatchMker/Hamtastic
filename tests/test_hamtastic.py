"""Tests with simulated radios: pip install pytest && python -m pytest"""
import json
import socket
import threading
import time
import xmlrpc.client
from types import SimpleNamespace
from xmlrpc.server import SimpleXMLRPCServer

import pytest

from hamtastic.bridge import Bridge, wanted_khz
from hamtastic.links import FldigiLink, JS8CallLink, LinkDown, MeshCoreLink, MeshLink, split_text
from hamtastic.store import Store
from hamtastic.web import create_app


class FakeMesh:
    connected = confirms = True

    def __init__(self):
        self.sent, self.results, self.start = [], [], lambda: None

    def channels(self):
        return []

    def send(self, text, channel, on_result):
        self.sent.append(text)
        self.results.append(on_result)


class FakeHF:
    connected, transmitting, callsign, version = True, False, "W3XYZ", ""

    def __init__(self):
        self.sent, self.start, self.error = [], lambda: None, None
        self.dial, self.tuned, self.autoreply = 0, [], True

    def set_frequency(self, hz):
        self.tuned.append(hz)

    def set_autoreply(self, on):
        self.tuned.append(on)
        self.autoreply = on

    def send(self, text):
        if self.error:
            raise self.error
        self.sent.append(text)


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.setattr("hamtastic.bridge.MESH_GAP", 0)
    b = Bridge(Store(tmp_path / "test.db"))
    b.mesh, b.js8call, b.fldigi = FakeMesh(), FakeHF(), FakeHF()
    b.store.save_settings({"hf_enabled": True, "groups": ["@CLUB"]})
    return b


def statuses(b, link=None):
    return [m["status"] for m in b.store.recent() if m["direction"] == "out" and link in (None, m["link"])]


def wait_for(check, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


# -- mesh -> HF -------------------------------------------------------------
def test_only_prefixed_mesh_texts_go_to_hf(bridge):
    for text in ("hello", "HFhello", "the HF: band", "HF:", "HF bob: hi"):
        bridge.on_mesh_text("mesh", "BOB", text, 0)
        bridge._hf_worker()
    assert bridge.js8call.sent == []
    bridge.on_mesh_text("mesh", "BOB", "hf: hello  there 😀", 0)
    bridge._hf_worker()
    assert bridge.js8call.sent == ["@CLUB HELLO THERE -BOB"]
    assert statuses(bridge) == ["sent"]


def test_fldigi_message_identifies_the_station(bridge):
    bridge.on_mesh_text("mesh", "BOB", "FL: hi", 0)
    bridge._hf_worker()
    assert bridge.fldigi.sent == ["@CLUB DE W3XYZ HI -BOB DE W3XYZ"]


def test_transmit_switch_holds_messages(bridge):
    bridge.store.save_settings({"hf_enabled": False})
    bridge.on_mesh_text("mesh", "BOB", "HF: hi", 0)
    bridge._hf_worker()
    assert bridge.js8call.sent == [] and statuses(bridge) == ["queued"]
    bridge.store.save_settings({"hf_enabled": True})
    bridge._hf_worker()
    assert len(bridge.js8call.sent) == 1


def test_hourly_limit_applies_to_relayed_messages_only(bridge):
    bridge.store.save_settings({"hf_per_hour": 1})
    for _ in range(3):
        bridge.on_mesh_text("mesh", "BOB", "HF: hi", 0)
        bridge._hf_worker()
    assert len(bridge.js8call.sent) == 1
    bridge.queue("js8call", "", "from the dashboard")
    bridge._hf_worker()
    assert bridge.js8call.sent[-1] == "@CLUB FROM THE DASHBOARD"


def test_day_and_night_bands():
    settings = {"band_mode": "auto", "day_khz": 7078, "night_khz": 3578, "day_start": "14:00", "day_end": "21:00"}
    at = lambda hour, **changes: wanted_khz({**settings, **changes}, hour * 3600)  # noqa: E731
    assert [at(h) for h in (0, 13.99, 14, 20.99, 21)] == [3578, 3578, 7078, 7078, 3578]
    assert [at(h, day_end="01:00") for h in (0, 2, 23)] == [7078, 3578, 7078]
    assert at(0, band_mode="day") == 7078 and at(0, band_mode="manual") is None


def test_band_is_tuned_once_and_not_while_transmitting(bridge):
    bridge.js8call.transmitting = True
    bridge.store.save_settings({"band_mode": "night", "antenna_by_hand": False})
    bridge._hf_worker()
    assert bridge.js8call.tuned == []
    bridge.js8call.transmitting = False
    for _ in range(3):
        bridge._hf_worker()
    bridge.store.save_settings({"band_mode": "day"})
    bridge._hf_worker()
    assert bridge.js8call.tuned == [3578000, 7078000]


def test_nothing_transmits_until_the_antenna_is_confirmed(bridge, tmp_path):
    bridge.hold_file = tmp_path / "antenna.hold"
    bridge.store.save_settings({"band_mode": "night"})
    bridge.queue("js8call", "K1ABC", "hi")
    bridge._hf_worker()
    # Autoreply goes off before the radio moves.
    assert bridge.js8call.tuned == [False, 3578000]
    assert bridge.js8call.sent == [] and bridge.hold_file.exists()
    client = create_app(bridge).test_client()
    assert client.get("/api/state").json["antenna_needed"] == "80 m"
    assert client.post("/api/antenna", json={"band": "40 m"}).status_code == 400
    assert client.post("/api/antenna", json={"band": "80 m"}).status_code == 200
    bridge._hf_worker()
    assert bridge.js8call.sent == ["K1ABC MSG HI"] and not bridge.hold_file.exists()
    assert bridge.js8call.tuned[-1] is True
    bridge.store.save_settings({"band_mode": "day"})
    assert bridge.hf_hold(bridge.store.recent()[0], bridge.store.settings()) == ""  # not moved yet
    bridge._follow_band()
    assert bridge.antenna_needed() == "40 m" and bridge.hold_file.exists()


def test_waits_until_js8call_has_autoreply_on(bridge):
    bridge.js8call.autoreply = None
    bridge.js8call.set_autoreply = lambda on: bridge.js8call.tuned.append(on)   # no answer yet
    bridge.queue("js8call", "K1ABC", "hi")
    bridge._hf_worker()
    bridge._hf_worker()
    assert bridge.js8call.sent == [] and bridge.js8call.tuned == [True]
    bridge.js8call.autoreply = True
    bridge._hf_worker()
    assert bridge.js8call.sent == ["K1ABC MSG HI"]


# -- confirmation and replay ------------------------------------------------
def test_acknowledgement_confirms(bridge):
    bridge.on_mesh_text("mesh", "BOB", "HF K1ABC: hi", 0)
    bridge._hf_worker()
    assert bridge.js8call.sent == ["K1ABC MSG HI -BOB"]
    bridge.on_directed("N0PE", "W3XYZ", "ACK", "")
    bridge.on_directed("K1ABC", "K9ZZZ", "ACK", "")
    assert statuses(bridge) == ["waiting"]
    bridge.on_directed("K1ABC", "W3XYZ", "ACK", "")
    assert statuses(bridge) == ["confirmed"]


def test_resends_then_waits_for_replay(bridge):
    message = bridge.queue("js8call", "K1ABC", "hi")
    for _ in range(5):
        bridge._hf_worker()
        bridge.store._run("UPDATE messages SET deadline=1 WHERE status='waiting'")
        bridge._timer()
    assert len(bridge.js8call.sent) == 3  # first try and two automatic resends
    assert statuses(bridge) == ["unconfirmed"]
    assert bridge.store.requeue(message, manual=True)
    bridge._hf_worker()
    assert len(bridge.js8call.sent) == 4 and statuses(bridge) == ["waiting"]


def test_one_outstanding_message_per_station(bridge):
    bridge.queue("js8call", "K1ABC", "one")
    bridge.queue("js8call", "K1ABC", "two")
    bridge.queue("js8call", "K2DEF", "three")
    for _ in range(3):
        bridge._hf_worker()
    assert bridge.js8call.sent == ["K1ABC MSG ONE", "K2DEF MSG THREE"]
    bridge.on_directed("K1ABC", "W3XYZ", "ACK", "")
    bridge._hf_worker()
    assert bridge.js8call.sent[-1] == "K1ABC MSG TWO"


def test_mesh_confirmation_and_failure(bridge):
    bridge.queue("mesh", "", "hi")
    bridge._mesh_worker()
    bridge.mesh.results[0](False, "No node heard it")
    assert statuses(bridge) == ["waiting"]
    bridge.store._run("UPDATE messages SET deadline=1")
    bridge._timer()
    bridge._mesh_worker()
    bridge.mesh.results[1](True, "Heard")
    assert len(bridge.mesh.sent) == 2 and statuses(bridge) == ["confirmed"]


def test_link_down_keeps_message_queued(bridge):
    bridge.js8call.error = LinkDown("gone")
    bridge.queue("js8call", "K1ABC", "hi")
    bridge._hf_worker()
    message = bridge.store.recent()[0]
    assert (message["status"], message["tries"]) == ("queued", 0)


def test_restart_does_not_resend_by_itself(tmp_path):
    store = Store(tmp_path / "x.db")
    message = store.add_outgoing("js8call", "K1ABC", "HI")
    store.claim(message)
    assert Store(tmp_path / "x.db").get(message)["status"] == "unconfirmed"


# -- HF -> mesh -------------------------------------------------------------
def test_relays_only_our_traffic_unless_switched_on(bridge):
    bridge.on_directed("K1ABC", "W3XYZ", "MSG", "to me")
    bridge.on_directed("K1ABC", "@CLUB", "", "to club")
    bridge.on_directed("K1ABC", "K9ZZZ", "", "private")
    bridge.on_directed("K1ABC", "@HB", "HEARTBEAT", "FN32")
    for _ in range(4):
        bridge._mesh_worker()
    assert bridge.mesh.sent == ["K1ABC: to me", "K1ABC>@CLUB: to club"]
    bridge.store.save_settings({"all_traffic": True})
    bridge.on_directed("K1ABC", "K9ZZZ", "", "public")
    bridge.on_directed("K1ABC", "@HB", "HEARTBEAT", "FN32")
    bridge._mesh_worker()
    bridge._mesh_worker()
    assert bridge.mesh.sent[2:] == ["K1ABC>K9ZZZ: public"]


def test_fldigi_lines(bridge):
    bridge.on_fldigi_line("CQ CQ DE N0PE")
    bridge.on_fldigi_line("W3XYZ de K1ABC hello")
    bridge.on_fldigi_line("CLUB net tonight")
    for _ in range(3):
        bridge._mesh_worker()
    relayed = bridge.mesh.sent
    assert relayed[0] == "W3XYZ de K1ABC hello" and len(relayed) == 2
    assert all(bridge.parse_prefix(t) is None for t in relayed)  # no loop between gateways


def test_split_text_respects_byte_limit():
    text = "é" * 150 + " " + "word " * 80
    chunks = split_text(text)
    assert all(len(c.encode()) <= 200 for c in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


# -- the links themselves ---------------------------------------------------
class FakeJS8Call:
    """Speaks the JS8Call-improved protocol."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.sent = []
        threading.Thread(target=self.run, daemon=True).start()

    def emit(self, kind, value="", **params):
        line = json.dumps({"params": params, "type": kind, "value": value}, ensure_ascii=False) + "\n"
        self.client.sendall(line.encode())

    def run(self):
        while True:
            self.client, _ = self.server.accept()
            for line in self.client.makefile(encoding="utf-8"):
                message = json.loads(line)
                if message["type"] == "STATION.GET_CALLSIGN":
                    self.emit("STATION.CALLSIGN", "W3XYZ")
                elif message["type"] == "STATION.VERSION":
                    self.emit("STATION.VERSION", VERSION="3.1.0")
                elif message["type"] == "STATION.SET_AUTO_REPLY":
                    self.emit("STATION.SET_AUTO_REPLY", AUTO_REPLY=message["value"] == "true")
                elif message["type"] == "TX.SEND_MESSAGE":
                    self.sent.append(message["value"])
                    self.emit("RIG.PTT", "on", PTT=True)
                    self.emit("TX.START")
                    self.emit("TX.END")
                    self.emit("RIG.PTT", "off", PTT=False)
                    if " MSG " in message["value"]:
                        to = message["value"].split()[0]
                        self.emit("RX.DIRECTED", "W3XYZ ACK ♢ ", FROM=to, TO="W3XYZ", CMD=" ACK")


def test_js8call_link_end_to_end(bridge):
    radio = FakeJS8Call()
    bridge.js8call = JS8CallLink("127.0.0.1", radio.port, bridge.on_directed)
    bridge.start()
    assert wait_for(lambda: bridge.callsign() == "W3XYZ")
    bridge.on_mesh_text("mesh", "BOB", "HF K1ABC: hi", 0)
    assert wait_for(lambda: statuses(bridge, "js8call") == ["confirmed"])
    assert radio.sent == ["K1ABC MSG HI -BOB"]
    radio.emit("RX.DIRECTED", "W3XYZ MSG HELLO BOB ♢ ", FROM="K1ABC", TO="W3XYZ", CMD=" MSG")
    radio.emit("RX.DIRECTED", "K1ABC: @CLUB  OLD STYLE ♢ ", FROM="K1ABC", TO="@CLUB", CMD=" ")
    assert wait_for(lambda: len(bridge.mesh.sent) == 2)
    assert bridge.mesh.sent == ["K1ABC: HELLO BOB", "K1ABC>@CLUB: OLD STYLE"]
    radio.client.shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: not bridge.js8call.connected)
    assert wait_for(lambda: bridge.js8call.connected)


def test_fldigi_link_end_to_end():
    server = SimpleXMLRPCServer(("127.0.0.1", 0), allow_none=True, logRequests=False)
    log, incoming, polls = [], [b"noise\nW3XYZ de K", b"1ABC hi\n"], {"left": 0}

    def transmit():
        polls["left"] = 2
        log.append("tx")

    def state():
        polls["left"] -= 1
        return "TX" if polls["left"] >= 0 else "RX"

    server.register_function(lambda: xmlrpc.client.Binary(incoming.pop(0) if incoming else b""), "rx.get_data")
    server.register_function(state, "main.get_trx_state")
    server.register_function(transmit, "main.tx")
    server.register_function(lambda: None, "text.clear_tx")
    server.register_function(lambda t: log.append(t), "text.add_tx")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    lines = []
    link = FldigiLink("127.0.0.1", server.server_address[1], lines.append)
    link.start()
    assert wait_for(lambda: lines == ["noise", "W3XYZ de K1ABC hi"])
    link.send("HI ^r THERE")
    assert log == ["\nHI r THERE\n^r", "tx"] and not link.transmitting


def test_mesh_link_acks_and_names():
    got, results, callbacks = [], [], []
    link = MeshLink("", lambda *a: got.append(a))
    link.iface = SimpleNamespace(
        myInfo=SimpleNamespace(my_node_num=1), nodes={"!0000beef": {"user": {"shortName": "BOB"}}},
        sendText=lambda text, **k: callbacks.append(k["onResponse"]))
    link._receive({"from": 1, "fromId": "!00000001", "decoded": {"text": "own"}}, link.iface)
    link._receive({"from": 2, "fromId": "!0000beef", "to": 0xFFFFFFFF, "channel": 2,
                   "decoded": {"text": "hi"}}, link.iface)
    link._receive({"from": 2, "fromId": "!0000beef", "to": 1, "decoded": {"text": "direct"}}, link.iface)
    assert got == [("BOB", "hi", 2), ("BOB", "direct", None)]
    for reason in ("NONE", "MAX_RETRANSMIT"):
        link.send("hello", 0, lambda *a: results.append(a))
        callbacks[-1]({"decoded": {"routing": {"errorReason": reason}}})
    assert [ok for ok, _ in results] == [True, False]
    assert callbacks[0].__name__ == "onAckNak"  # the library checks for this name


def test_only_the_relay_channel_can_use_hf(bridge):
    bridge.on_mesh_text("mesh", "EVE", "HF: from another channel", 3)
    bridge.on_mesh_text("mesh", "EVE", "HF: direct message", None)
    bridge.on_mesh_text("meshcore", "EVE", "HF: public channel", 0)
    assert statuses(bridge) == []
    bridge.on_mesh_text("meshcore", "BOB", "HF: hi", 1)
    assert statuses(bridge) == ["queued"]


def test_hf_goes_to_both_meshes(bridge):
    bridge.meshcore = FakeMesh()
    bridge.meshcore.confirms = False
    bridge.on_directed("K1ABC", "@CLUB", "", "hi")
    bridge._mesh_worker("mesh")
    bridge._mesh_worker("meshcore")
    assert bridge.mesh.sent == bridge.meshcore.sent == ["K1ABC>@CLUB: hi"]
    assert statuses(bridge, "mesh") == ["waiting"] and statuses(bridge, "meshcore") == ["sent"]


def test_mesh_to_mesh_over_hf(bridge, tmp_path):
    """A node, its gateway, HF, the far gateway, and both meshes there."""
    far = Bridge(Store(tmp_path / "far.db"))
    far.mesh, far.meshcore, far.js8call = FakeMesh(), FakeMesh(), FakeHF()
    far.js8call.callsign = "K1ABC"
    bridge.store.save_settings({"default_to": "K1ABC"})
    bridge.on_mesh_text("mesh", "BOB", "HF: dinner at 6", 0)
    bridge._hf_worker()
    to, command, text = bridge.js8call.sent[0].split(" ", 2)
    far.on_directed("W3XYZ", to, command, text)
    bridge.on_directed("K1ABC", "W3XYZ", "ACK", "")
    far._mesh_worker("mesh")
    far._mesh_worker("meshcore")
    assert far.mesh.sent == far.meshcore.sent == ["W3XYZ: DINNER AT 6 -BOB"]
    assert statuses(bridge) == ["confirmed"]


def test_meshcore_link_with_simulated_radio():
    """Runs the real meshcore library against a radio on a pseudo-terminal."""
    pty = pytest.importorskip("pty")
    import os
    import tty
    radio, port = pty.openpty()
    tty.setraw(port)
    waiting, sent, got = [b"BOB: old news"], [], []

    def emit(frame):
        os.write(radio, b">" + len(frame).to_bytes(2, "little") + frame)

    def run():
        buffer = b""
        while True:
            buffer += os.read(radio, 1024)
            while len(buffer) >= 3 and len(buffer) >= 3 + (size := int.from_bytes(buffer[1:3], "little")):
                frame, buffer = buffer[3:3 + size], buffer[3 + size:]
                if frame[0] == 0x01:    # app start -> self info
                    emit(b"\x05" + bytes(57) + b"GATE")
                elif frame[0] == 0x0A:  # next message
                    emit(b"\x08\x01\xff\x00" + bytes(4) + waiting.pop(0) if waiting else b"\x0a")
                elif frame[0] == 0x1F:  # channel info
                    index = frame[1]
                    name = {0: b"Public", 1: b"Family"}.get(index, b"")
                    emit(b"\x12" + bytes([index]) + name.ljust(32, b"\0") + bytes(16) if index < 8 else b"\x01\x02")
                elif frame[0] == 0x03:  # channel message
                    sent.append((frame[2], frame[7:].decode()))
                    emit(b"\x00")

    threading.Thread(target=run, daemon=True).start()
    link = MeshCoreLink(os.ttyname(port), lambda *a: got.append(a))
    link.start()
    assert wait_for(lambda: link.connected, 20)
    assert link.channels() == [{"index": 0, "name": "Public"}, {"index": 1, "name": "Family"}]
    link.send("word " * 40, 1, None)
    assert [c for c, _ in sent] == [1, 1] and all(len(t) <= 130 for _, t in sent)
    waiting.append(b"BOB: HF: hi")
    emit(b"\x83")
    assert wait_for(lambda: got == [("BOB", "HF: hi", 1)])  # and not the old news


# -- dashboard --------------------------------------------------------------
def test_api(bridge):
    client = create_app(bridge).test_client()
    assert client.get("/").status_code == 200
    assert client.post("/api/send", json={"link": "js8call", "to": "K1ABC", "text": "hi"}).status_code == 200
    message = client.get("/api/state").json["messages"][0]
    assert message["status"] == "queued"
    assert client.post(f"/api/messages/{message['id']}/cancel", json={}).status_code == 200
    assert client.post(f"/api/messages/{message['id']}/replay", json={}).status_code == 200
    assert client.post("/api/settings", json={"groups": "club, @net"}).json["groups"] == ["@CLUB", "@NET"]
    for bad in ({"callsign": "nope"}, {"fldigi_prefix": "HF"}, {"retries": 99}, {"x": 1}, {"hf_enabled": "yes"},
                {"band_mode": "noon"}, {"day_start": "25:00"}, {"day_khz": 5}):
        assert client.post("/api/settings", json=bad).status_code == 400


def test_dashboard_access(bridge):
    local = create_app(bridge).test_client()
    assert local.post("/api/send", data={"link": "js8call", "text": "x"}).status_code == 415
    assert local.get("/api/state", headers={"Host": "evil.example"}).status_code == 403
    locked = create_app(bridge, "secret").test_client()
    assert locked.get("/api/state").status_code == 401
    assert locked.get("/api/state", auth=("me", "wrong")).status_code == 401
    assert locked.get("/api/state", auth=("me", "secret"), headers={"Host": "pi.local:8073"}).status_code == 200
