# Hamtastic

Relays text messages between a [Meshtastic](https://meshtastic.org) mesh and HF radio, through [JS8Call-improved](https://github.com/JS8Call-improved/JS8Call-improved) and FLdigi. One Python program, with a dashboard that keeps every message and lets you replay the ones nobody confirmed.

> **This keys your transmitter.** Prefixed mesh messages go out on HF under your callsign without anyone approving each one. Make sure relaying other people's messages is legal where you operate, and that a control operator is in charge of the station. HF transmit is off until you switch it on in the dashboard.

## Install

You need Python 3.11 or newer, a Meshtastic radio on USB, and JS8Call-improved, FLdigi, or both.

```
git clone https://github.com/TheWatchMker/Hamtastic
cd Hamtastic
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m hamtastic
```

On Windows, use `.venv\Scripts\python` in place of `.venv/bin/python`.

Then open <http://localhost:8073>, set your groups under Settings, and turn on **Transmit on HF**.

**JS8Call-improved:** in Settings > Reporting, enable the TCP server API and accept TCP requests (port 2442). Leave its message box empty, because JS8Call holds queued messages while something is typed there.

**FLdigi:** set `enabled = true` under `[fldigi]` in `config.toml`. FLdigi's XML-RPC server (port 7362) is on by default.

## Sending from the mesh

| Mesh message | What happens |
| --- | --- |
| `HF: net check in` | JS8Call, to your default destination |
| `HF K1ABC: running late` | JS8Call, to K1ABC, who can confirm it |
| `HF @CLUB: hello` | JS8Call, to a group |
| `FL: hello` | FLdigi |
| `anything else` | Stays on the mesh |

The sender's Meshtastic short name is added to the end. You can change both prefixes in Settings.

## What reaches the mesh

Messages to your callsign and to the groups in Settings. Turn on **Relay all HF traffic** to pass on every text heard; heartbeats, signal reports and queries are never relayed.

FLdigi has no addressing, so Hamtastic relays lines that mention your callsign or one of your groups. With all traffic on, it relays every line FLdigi decodes, noise included, so set FLdigi's squelch first.

## Confirmation and replay

| Sent to | Confirmed when |
| --- | --- |
| A callsign over JS8Call | Their JS8Call acknowledges it (they need autoreply on) |
| A JS8Call group, or FLdigi | Never: there is no acknowledgement |
| The mesh | At least one other node hears it |

Without a confirmation, Hamtastic resends (twice by default, 10 minutes apart), then marks the message **Not confirmed**. Replay it from the dashboard whenever you like. Messages also wait while a radio is disconnected, for up to two hours.

## Configuration

Copy `config.example.toml` to `config.toml` for connection settings. Two are worth knowing:

- **`[meshtastic] port`**: set this if your rig's CAT cable is also on USB, so Hamtastic doesn't open it by mistake.
- **`[web] host` and `password`**: set the host to `0.0.0.0` and choose a password to use the dashboard from your phone. The connection isn't encrypted, so keep it on your own network.

## Run at boot (Linux)

Create `/etc/systemd/system/hamtastic.service`, changing the user and paths to match yours:

```
[Unit]
Description=Hamtastic
After=network.target

[Service]
User=pi
WorkingDirectory=/home/pi/Hamtastic
ExecStart=/home/pi/Hamtastic/.venv/bin/python -m hamtastic
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```
sudo systemctl daemon-reload
sudo systemctl enable --now hamtastic
```

## Upgrading from the Node-RED version

Node-RED and the two separate scripts are no longer used. Stop them, then install as above. The original JS8Call isn't supported or tested. Rename channels and change their keys in the Meshtastic app.

## Development

`hamtastic/links.py` talks to the radios, `bridge.py` decides what is relayed, `store.py` keeps messages, and `web.py` serves the dashboard. The tests simulate all three radios:

```
.venv/bin/pip install pytest
.venv/bin/python -m pytest
```

## Thanks

Thanks to [JFrancis42](https://github.com/jfrancis42) for [JS8Net](https://github.com/jfrancis42/js8net), which the first version was built on, and to [yNosGR](https://github.com/yNosGR) for the install instructions.

## License

[MIT](LICENSE)
