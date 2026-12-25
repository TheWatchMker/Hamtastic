# Hamtastic

Links local LoRa meshes over HF radio: a text from someone's [Meshtastic](https://meshtastic.org) or [MeshCore](https://github.com/meshcore-dev/MeshCore) node goes out on HF, and a gateway at the other end puts it on the mesh there. It works through [JS8Call-improved](https://github.com/JS8Call-improved/JS8Call-improved) and FLdigi. It is one Python program, with a dashboard that keeps every message and lets you replay the ones nobody confirmed.

```
your nodes <-LoRa-> gateway <-HF-> gateway <-LoRa-> their nodes
```

> **This keys your transmitter.** Prefixed mesh messages go out on HF under your callsign without anyone approving each one. Make sure relaying other people's messages is legal where you operate, and that a control operator is in charge of the station. HF transmit is off until you switch it on in the dashboard. HF is not encrypted, so anything relayed can be read by anyone listening, even if it came from a private mesh channel.

**New here? Follow the [step-by-step setup guide](docs/HOWTO.md).** It covers the mesh radios, JS8Call, a first test and troubleshooting.

## Install on a Raspberry Pi

On the 64-bit **desktop** version of Raspberry Pi OS (Trixie), open a terminal and run:

```
curl -fsSL https://raw.githubusercontent.com/TheWatchMker/Hamtastic/main/install.sh | bash
```

It installs Hamtastic and JS8Call-improved, asks a few questions, and sets both to start with the Pi. Run it again to update. Details are in the [setup guide](docs/HOWTO.md#raspberry-pi-one-line).

## Install by hand

You need Python 3.11 or newer, a Meshtastic or MeshCore radio on USB, and JS8Call-improved, FLdigi, or both.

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

## Meshtastic, MeshCore, or both

The two can't talk to each other, and a radio runs one or the other. For both, connect two radios. HF messages then go out on both meshes, and either one can send to HF. Hamtastic doesn't pass messages directly from one mesh to the other.

MeshCore is off by default. Flash its radio with the **USB companion** firmware, then in `config.toml` set `enabled = true` and the `port` under `[meshcore]`, and the Meshtastic `port` too if you use both.

**Use a private channel.** Create one with its own key for your group, on every node including the gateway, then choose it in Settings. Only that channel can use HF; direct messages and other channels can't. MeshCore's channel 0 and Meshtastic's default channel are public.

## Linking two gateways

Run Hamtastic at both ends. On each, set **Default HF destination** to the other gateway's callsign. `HF: dinner at 6` then goes to that gateway, which acknowledges it and puts it on its mesh. Turn on autoreply in JS8Call at both ends, or nothing is acknowledged. The acknowledgement means the far gateway has the message, not that a person has read it.

## Sending from the mesh

| Mesh message | What happens |
| --- | --- |
| `HF: net check in` | JS8Call, to your default destination |
| `HF K1ABC: running late` | JS8Call, to K1ABC, who can confirm it |
| `HF @CLUB: hello` | JS8Call, to a group |
| `FL: hello` | FLdigi |
| `anything else` | Stays on the mesh |

The sender's Meshtastic short name or MeshCore name is added to the end. You can change both prefixes in Settings.

## What reaches the mesh

Messages to your callsign and to the groups in Settings. Turn on **Relay all HF traffic** to pass on every text heard; heartbeats, signal reports and queries are never relayed.

FLdigi has no addressing, so Hamtastic relays lines that mention your callsign or one of your groups. With all traffic on, it relays every line FLdigi decodes, noise included, so set FLdigi's squelch first.

## Confirmation and replay

| Sent to | Confirmed when |
| --- | --- |
| A callsign over JS8Call | Their JS8Call acknowledges it (they need autoreply on) |
| A JS8Call group, or FLdigi | Never: there is no acknowledgement |
| Meshtastic | At least one other node hears it |
| MeshCore | Never: channel messages have no acknowledgement |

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

`hamtastic/links.py` talks to the radios, `bridge.py` decides what is relayed, `store.py` keeps messages, and `web.py` serves the dashboard. The tests simulate all the radios:

```
.venv/bin/pip install pytest
.venv/bin/python -m pytest
```

## Thanks

Thanks to [JFrancis42](https://github.com/jfrancis42) for [JS8Net](https://github.com/jfrancis42/js8net), which the first version was built on, and to [yNosGR](https://github.com/yNosGR) for the install instructions.

## License

[MIT](LICENSE)
