"""Fill in JS8Call's settings for a gateway. Used by install.sh.

python -m hamtastic.js8setup FILE CALLSIGN GRID [--rig ic705|g90|trusdx|trusdx-usb|usdx|other] [--port DEVICE] [--audio]
"""
import argparse
import os
import shutil
import subprocess
from pathlib import Path

from . import trusdx

SECTION = "[Configuration]"

# What Hamtastic needs from JS8Call
NEEDED = {
    "TCPEnabled": "true",
    "AcceptTCPRequests": "true",
    "TCPServer": "127.0.0.1",
    "TCPServerPort": "2442",
    "AutoreplyOnAtStartup": "true",
    "AutoreplyConfirmation": "false",
    "TxIdleWatchdog": "0",
    "TransmitOFF": "false",
}
RIGS = {
    "ic705": {"Rig": "Icom IC-705", "CATSerialRate": "19200", "PTTMethod": "PTT_method_CAT",
              "DataMode": "data_mode_data"},
    # RTS and DTR held low: a Digirig keys the radio when software raises RTS.
    "g90": {"Rig": "Xiegu G90", "CATSerialRate": "19200", "PTTMethod": "PTT_method_CAT",
            "DataMode": "data_mode_none", "CATForceRTS": "true", "RTS": "false",
            "CATForceDTR": "true", "DTR": "false"},
    # Opening the port can restart the radio unless DTR is held high.
    "trusdx": {"Rig": "DL2MAN (tr)uSDX", "CATSerialRate": "115200", "PTTMethod": "PTT_method_CAT",
               "DataMode": "data_mode_none", "CATForceDTR": "true", "DTR": "true",
               "CATForceRTS": "true", "RTS": "false"},
    # hamtastic.trusdx stands in for the radio. Its port has no DTR or RTS lines.
    "trusdx-usb": {"Rig": "DL2MAN (tr)uSDX", "CATSerialRate": "115200", "PTTMethod": "PTT_method_CAT",
                   "DataMode": "data_mode_none", "CATForceDTR": "false", "CATForceRTS": "false",
                   "SoundInName": trusdx.RX_NAME, "SoundInId": f"@ByteArray({trusdx.RX_DEVICE})",
                   "SoundOutName": trusdx.TX_NAME, "SoundOutId": f"@ByteArray({trusdx.TX_DEVICE})"},
    "usdx": {"Rig": "Kenwood TS-480", "CATSerialRate": "38400", "PTTMethod": "PTT_method_CAT",
             "DataMode": "data_mode_none"},
    "other": {},
}


def usb_audio():
    """The names JS8Call uses for the one USB sound card, or {} if that's unclear."""
    names = {}
    for kind, key, prefix in (("sources", "SoundIn", "alsa_input.usb"), ("sinks", "SoundOut", "alsa_output.usb")):
        try:
            text = subprocess.run(["pactl", "list", kind], capture_output=True, text=True, timeout=10,
                                  env={**os.environ, "LC_ALL": "C"}).stdout
        except (OSError, subprocess.TimeoutExpired):
            return {}
        found, name = [], ""
        for line in map(str.strip, text.splitlines()):
            if line.startswith("Name: "):
                name = line[6:]
            elif line.startswith("Description: ") and name.startswith(prefix):
                found.append((name, line[13:]))
        if len(found) != 1:
            return {}
        device, description = found[0]
        names[f"{key}Name"] = quoted(description)
        names[f"{key}Id"] = f"@ByteArray({device})"
    return names


def quoted(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def update(text, values):
    """Set values in the [Configuration] section, leaving everything else alone."""
    lines = text.splitlines()
    if SECTION not in lines:
        lines += [""] * bool(lines) + [SECTION]
    start = lines.index(SECTION) + 1
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("[")), len(lines))
    body = [line for line in lines[start:end] if line.strip() and line.split("=", 1)[0] not in values]
    new = [f"{key}={value}" for key, value in values.items()]
    return "\n".join(lines[:start] + new + body + [""] + lines[end:]) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    parser.add_argument("callsign")
    parser.add_argument("grid")
    parser.add_argument("--rig", choices=RIGS, default="other")
    parser.add_argument("--port", default="")
    parser.add_argument("--audio", action="store_true")
    args = parser.parse_args()

    values = {**NEEDED, **RIGS[args.rig]}
    if args.rig != "other":   # clear what a different rig may have needed
        values = {"CATForceDTR": "false", "CATForceRTS": "false", **values}
    if args.callsign:
        values["MyCall"] = args.callsign
    if args.grid:
        values["MyGrid"] = args.grid
    if args.rig == "trusdx-usb":
        args.port, args.audio = str(trusdx.PTY_LINK), False
    if args.port:
        values["CATSerialPort"] = args.port
    sound = usb_audio() if args.audio else {}
    values.update(sound)

    old = ""
    if args.file.exists():
        old = args.file.read_text(encoding="utf-8")
        shutil.copy2(args.file, args.file.with_suffix(".ini.before-hamtastic"))
    args.file.parent.mkdir(parents=True, exist_ok=True)
    args.file.write_text(update(old, values), encoding="utf-8")
    if args.audio and not sound:
        print("NO_AUDIO")


if __name__ == "__main__":
    main()
