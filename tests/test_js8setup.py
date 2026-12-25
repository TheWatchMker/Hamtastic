"""Tests for the JS8Call settings written by install.sh."""
import sys

from hamtastic import js8setup


def test_update_keeps_other_settings():
    old = "[Common]\nMode=JS8\nMyCall=keep\n\n[Configuration]\nMyCall=OLD\nFont=x\n\n[MultiSettings]\nCurrentName=Default\n"
    new = js8setup.update(old, {"MyCall": "W3XYZ", "TCPEnabled": "true"})
    assert new == ("[Common]\nMode=JS8\nMyCall=keep\n\n[Configuration]\nMyCall=W3XYZ\nTCPEnabled=true\nFont=x\n\n"
                   "[MultiSettings]\nCurrentName=Default\n")
    assert js8setup.update("", {"MyCall": "W3XYZ"}) == "[Configuration]\nMyCall=W3XYZ\n\n"


def test_writes_file_and_backs_up(tmp_path, monkeypatch):
    ini = tmp_path / "JS8Call.ini"
    ini.write_text("[Configuration]\nMyCall=OLD\n")
    monkeypatch.setattr(sys, "argv", ["x", str(ini), "W3XYZ", "FM29", "--rig", "ic705", "--port", "/dev/rig"])
    js8setup.main()
    text = ini.read_text()
    assert "Rig=Icom IC-705" in text and "CATSerialPort=/dev/rig" in text and "AutoreplyConfirmation=false" in text
    assert "OLD" in (tmp_path / "JS8Call.ini.before-hamtastic").read_text()


def test_usb_audio_only_when_clear(monkeypatch):
    def pactl(cards):
        def run(command, **_):
            way = "input" if command[2] == "sources" else "output"
            text = "".join(f"Source #1\n\tName: alsa_{way}.usb-{c}\n\tDescription: {c} Audio\n" for c in cards)
            return type("R", (), {"stdout": "\tName: alsa_output.platform-hdmi\n\tDescription: HDMI\n" + text})
        return run
    monkeypatch.setattr(js8setup.subprocess, "run", pactl(["IC705"]))
    found = js8setup.usb_audio()
    assert found["SoundInName"] == '"IC705 Audio"' and found["SoundOutId"] == "@ByteArray(alsa_output.usb-IC705)"
    monkeypatch.setattr(js8setup.subprocess, "run", pactl(["IC705", "Headset"]))
    assert js8setup.usb_audio() == {}


def test_every_rig_in_the_installer_is_known():
    import re
    from pathlib import Path
    script = (Path(__file__).parent.parent / "install.sh").read_text()
    assert set(re.search(r'<<<"(ic705[^"]*)"', script)[1].split()) | {"trusdx-usb"} == set(js8setup.RIGS)
