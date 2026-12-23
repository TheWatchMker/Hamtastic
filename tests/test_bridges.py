"""Tests that need no radio: pip install pytest && pytest"""
import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from meshtastic.protobuf import channel_pb2

ROOT = Path(__file__).resolve().parent.parent


def load(filename, name):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mesh = load("MeshtasticImport.py", "mesh_bridge")
js8 = load("Node-red-Js8call.py", "js8_bridge")


@pytest.fixture
def device(monkeypatch):
    channel = channel_pb2.Channel(index=0, role=channel_pb2.Channel.Role.PRIMARY)
    channel.settings.name = "old"
    channel.settings.psk = b"\x01"
    dev = MagicMock()
    dev.localNode.channels = [channel]
    dev.localNode.getChannelByChannelIndex = lambda i: channel if i == 0 else None
    dev.channel = channel
    monkeypatch.setattr(mesh, "iface", dev)
    return dev


def test_split_text_respects_byte_limit():
    text = "é" * 150 + " " + "word " * 80
    chunks = mesh.split_text(text)
    assert all(len(c.encode()) <= mesh.MAX_TEXT_BYTES for c in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


def test_send_to_mesh(device):
    r = mesh.app.test_client().post("/send_message", json={"message": "hi"})
    assert r.status_code == 200
    device.sendText.assert_called_once_with("hi", "^all")


@pytest.mark.parametrize("body", [{}, {"message": None}, {"message": " "}])
def test_empty_messages_are_never_transmitted(device, monkeypatch, body):
    send = MagicMock()
    monkeypatch.setattr(js8.js8net, "send_message", send)
    assert mesh.app.test_client().post("/send_message", json=body).status_code == 400
    assert js8.app.test_client().post("/send_message", json=body).status_code == 400
    device.sendText.assert_not_called()
    send.assert_not_called()


def test_get_channels_hides_keys(device):
    r = mesh.app.test_client().get("/get_channels")
    assert r.json["channels"] == [{"index": 0, "role": "PRIMARY", "settings": {"name": "old"}}]


def test_set_channel_keeps_key_unless_given(device):
    client = mesh.app.test_client()
    client.post("/set_channel", json={"channel_index": 0, "channel_name": "new"})
    assert (device.channel.settings.name, device.channel.settings.psk) == ("new", b"\x01")
    device.localNode.writeChannel.assert_called_once_with(0)
    r = client.post("/set_channel", json={"channel_index": 0, "channel_name": "new", "psk": "random"})
    assert r.status_code == 200
    assert len(device.channel.settings.psk) == 32


def test_device_not_connected():
    r = mesh.app.test_client().post("/send_message", json={"message": "hi"})
    assert r.status_code == 503


def test_js8_send_addresses_allcall_group(monkeypatch):
    send = MagicMock()
    monkeypatch.setattr(js8.js8net, "send_message", send)
    js8.app.test_client().post("/send_message", json={"message": "hi", "destination": "ALLCALL"})
    send.assert_called_once_with("@ALLCALL hi")


def test_js8_forwards_only_directed(monkeypatch):
    post = MagicMock()
    monkeypatch.setattr(js8.requests, "post", post)
    js8.forward({"type": "RX.ACTIVITY", "value": "noise"})
    post.assert_not_called()
    js8.forward({"type": "RX.DIRECTED", "value": "N0CALL: @ALLCALL HI ♢"})
    assert post.call_args.kwargs["json"] == {"message": "N0CALL: @ALLCALL HI"}
