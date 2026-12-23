# Hamtastic

Relay text messages between a [Meshtastic](https://meshtastic.org) mesh and HF radio, using JS8Call and FLdigi, with Node-RED routing the traffic.

```
Meshtastic radio <-USB-> MeshtasticImport.py <-HTTP-> Node-RED <-HTTP-> Node-red-Js8call.py <-TCP-> JS8Call <-> HF rig
                                                         ^
                                                         +<--HTTP---> FLdigi bridge (not included, see below)
```

> **This keys your transmitter.** Once the flow is deployed, every text message received from the mesh is sent on HF under your callsign, with no confirmation step. Make sure that is legal where you operate, and that a control operator is in charge of the station.

## What's here

| File | Purpose |
| --- | --- |
| `MeshtasticImport.py` | Meshtastic <-> Node-RED bridge (port 5000) |
| `Node-red-Js8call.py` | JS8Call <-> Node-RED bridge (port 5003) |
| `Node-redFlow.json` | The Node-RED flow that connects them |
| `tests/` | Tests that run without a radio |

The flow also has nodes for an FLdigi bridge on port 5002, but that script is not in this repository yet. Until it is, Node-RED logs a connection error for the "Send to FLDIGI" node on each message; disable that node if you don't use it.

## Install

You need Python 3.10 or newer, Node-RED, and JS8Call.

```
git clone https://github.com/TheWatchMker/Hamtastic
cd Hamtastic
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

In JS8Call, open Settings > Reporting and turn on the TCP server API and "Accept TCP Requests" (port 2442). Also set the idle timeout to Disabled, or JS8Call stops transmitting when nobody touches the keyboard.

The JS8Call library used here targets the original JS8Call (2.x). For the JS8Call-improved fork, its author publishes [js8net-improved](https://github.com/jfrancis42/js8net-improved) instead, which has not been tested with Hamtastic.

## Node-RED flow

In the Node-RED editor, choose Import from the menu, select `Node-redFlow.json`, and deploy. It uses only built-in nodes.

**Upgrading?** The addresses Node-RED listens on have changed, so update the flow and both scripts together.

| Address | Used by |
| --- | --- |
| `POST /meshtastic/receive` | `MeshtasticImport.py` |
| `POST /js8call/receive` | `Node-red-Js8call.py` |
| `POST /receive_message` | FLdigi bridge |

## Run

```
.venv/bin/python MeshtasticImport.py
.venv/bin/python Node-red-Js8call.py
```

To run them at boot, create `/etc/systemd/system/hamtastic-mesh.service`, changing the user and paths to match yours:

```
[Unit]
Description=Hamtastic Meshtastic bridge
After=network.target

[Service]
User=pi
WorkingDirectory=/home/pi/Hamtastic
ExecStart=/home/pi/Hamtastic/.venv/bin/python MeshtasticImport.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Make a second copy named `hamtastic-js8call.service` that runs `Node-red-Js8call.py`. Keep `Restart=always`: that script exits when it loses JS8Call so that systemd can reconnect it. Then:

```
sudo systemctl daemon-reload
sudo systemctl enable --now hamtastic-mesh hamtastic-js8call
```

## Settings

Set these as environment variables (`Environment=NAME=value` in the service file).

| Variable | Default | Notes |
| --- | --- | --- |
| `NODE_RED_URL` | see addresses above | Where a script posts received messages; set per script |
| `MESHTASTIC_PORT` | auto-detect | e.g. `/dev/ttyUSB0`. **Set this if your rig's CAT cable is also on USB**, so it isn't probed |
| `MESHTASTIC_BRIDGE_HOST`, `MESHTASTIC_BRIDGE_PORT` | `127.0.0.1`, `5000` | |
| `JS8CALL_BRIDGE_HOST`, `JS8CALL_BRIDGE_PORT` | `127.0.0.1`, `5003` | |
| `JS8CALL_HOST`, `JS8CALL_PORT` | `127.0.0.1`, `2442` | |
| `JS8CALL_FORWARD_TYPES` | `RX.DIRECTED` | Comma-separated JS8Call message types to relay to the mesh |

The bridges have no password. If you change a `BRIDGE_HOST` so other machines can connect, anyone who can reach that port can transmit on your radio.

## HTTP API

| Request | Body |
| --- | --- |
| `POST :5000/send_message` | `{"message": "text", "destination": "^all"}` |
| `GET :5000/get_channels` | |
| `POST :5000/set_channel` | `{"channel_index": 0, "channel_name": "name", "psk": "random"}` (`psk` optional; omit to keep the current key) |
| `POST :5003/send_message` | `{"message": "text", "destination": "@ALLCALL"}` |

## Tests

```
.venv/bin/pip install pytest
.venv/bin/python -m pytest
```

## Thanks

Thanks to [JFrancis42](https://github.com/jfrancis42) for making [JS8Net](https://github.com/jfrancis42/js8net). It's worked great.
