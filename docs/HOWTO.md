# How to set up a Hamtastic gateway

This takes you from bare radios to a text that leaves one person's node, crosses HF, and arrives on nodes at the other end.

```
your nodes <-LoRa-> gateway A <-HF-> gateway B <-LoRa-> their nodes
```

Do every step at **both** gateways unless it says otherwise.

## Raspberry Pi: one line

The installer does steps 4, 5, 6 and 10 for you, and most of step 7.

**Before you run it**

- Use a Raspberry Pi 5 if you can. JS8Call-improved recommends its ARM version for the Pi 5 or newer; a Pi 4 may work.
- In Raspberry Pi Imager, choose **Raspberry Pi OS (64-bit)**, the desktop version based on Debian 13 (Trixie). Lite, 32-bit and older versions can't run this JS8Call.
- Read [step 2](#2-read-this-before-transmitting) and set up the mesh radio in [step 3](#3-set-up-the-mesh-radio). Put your private channel in **slot 1**.
- Plug in the mesh radio and the HF rig, and turn both on.

**Run it** in a terminal on the Pi, or over SSH:

```
curl -fsSL https://raw.githubusercontent.com/TheWatchMker/Hamtastic/main/install.sh | bash
```

It asks for your callsign, grid square, the other gateway's callsign, your mesh radio and your HF rig. At the end it shows the dashboard's address and password. Let it restart the Pi.

**After the restart**

1. JS8Call opens on the Pi's screen by itself. In **File > Settings > Audio**, check that the rig's sound card is chosen for both input and output.
2. Set the rig's own options from [Rig settings](#rig-settings), then set the frequency in JS8Call.
3. Open the dashboard. Your mesh and JS8Call should both say **connected**.
4. [Test JS8Call by itself](#test-js8call-by-itself), then do the [first test](#8-first-test).

**Good to know**

- **It can transmit after a power cut.** JS8Call starts with TX and autoreply on, so it can answer other stations by itself. Hamtastic's **Transmit on HF** switch doesn't stop that, and the switch also stays as you left it. When no operator is present, turn off **AUTO** and **TX** in JS8Call, or turn off the rig.
- **Update:** run the same line again. Your settings and messages are kept.
- **Change the radio or answer the questions again:** `bash ~/Hamtastic/install.sh --setup`. It makes a new dashboard password.
- **Change a port:** edit `~/Hamtastic/config.toml`, then run `sudo systemctl restart hamtastic`.
- **See what it's doing:** `journalctl -u hamtastic -f`
- **Remove it:** `bash ~/Hamtastic/install.sh --uninstall`
- If you already used JS8Call on this Pi, its old settings are saved as `~/.config/JS8Call.ini.before-hamtastic`.

### Building it into a box

For a Pi 5 and a RAK WisBlock node running from a built-in 5 V converter, with or without a (tr)uSDX inside.

1. Flash Raspberry Pi OS (64-bit) desktop, and set Wi-Fi and SSH in Raspberry Pi Imager.
2. In the Meshtastic app, set the RAK's region (US in the United States) and put your private channel in slot 1.
3. **With a (tr)uSDX inside, connect the HF antenna or a dummy load now.** JS8Call starts with transmit on at every boot.
4. Plug in the radios and run the installer. Choose:

   | Question | Box with a (tr)uSDX | Box without one |
   | --- | --- | --- |
   | Mesh radio | Meshtastic | Meshtastic |
   | HF rig | (tr)uSDX, then "Over the same USB cable" | The rig you'll plug in, or "Something else" |
   | Remote desktop (VNC) | Yes, since there's no screen | Yes |
   | Built-in 5 V converter | Yes, if it's rated 5 A or more | Yes, if it's rated 5 A or more |

5. After the restart, check the power settings. This should end in `1`:

   ```
   vcgencmd get_config usb_max_current_enable
   ```

**To set the power by hand,** run `sudo rpi-eeprom-config --edit`, add these lines at the end, save, and restart:

```
[all]
POWER_OFF_ON_HALT=1
PSU_MAX_CURRENT=5000
```

`PSU_MAX_CURRENT=5000` tells the Pi its supply can give 5 A. Don't set it if yours can't.

**Power button:** press once for the shutdown menu and again to confirm. One press turns it back on.

**Before you close the box,** shut the Pi down and check that the RAK and the (tr)uSDX both go dark. A battery on the RAK keeps it running.

## Setting it up by hand

1. [What you need](#1-what-you-need)
2. [Read this before transmitting](#2-read-this-before-transmitting)
3. [Set up the mesh radio](#3-set-up-the-mesh-radio): MeshCore, Meshtastic, or both
4. [Set up JS8Call-improved](#4-set-up-js8call-improved)
5. [Install Hamtastic](#5-install-hamtastic)
6. [Write config.toml](#6-write-configtoml)
7. [Start it and choose your settings](#7-start-it-and-choose-your-settings)
8. [First test](#8-first-test)
9. [Everyday use](#9-everyday-use)
10. [Start automatically](#10-start-automatically)
11. [FLdigi (optional)](#11-fldigi-optional)
12. [Troubleshooting](#12-troubleshooting)

## 1. What you need

At each gateway:

- A licensed operator and an HF rig already working with JS8Call-improved
- A computer (Windows, Linux or Raspberry Pi) with Python 3.11 or newer
- A LoRa radio on USB for the mesh. A radio runs MeshCore or Meshtastic, not both, so using both takes two radios.
- A USB **data** cable. Many charging cables carry no data.

Each person needs their own node running the same mesh firmware as their gateway. The two ends don't have to use the same mesh.

**Which mesh?**

| | MeshCore | Meshtastic |
| --- | --- | --- |
| Who relays | Repeaters only | Every node by default |
| Best when | There are repeaters in range | There are few or no repeaters |
| Hamtastic can tell a node heard the message | No | Yes, at least one node |

If your people already carry one, use that one.

## 2. Read this before transmitting

- **You are responsible for what goes out.** Anyone on your relay channel can transmit under your callsign.
- **HF isn't encrypted.** Everything relayed is public, even from a private mesh channel. Tell your group.
- **Stay with the station while HF transmit is on.** In the US, unattended digital stations on HF are limited by [47 CFR 97.221](https://www.law.cornell.edu/cfr/text/47/97.221) to certain band segments, or to replying to an attended station with a signal of 500 Hz or less. The usual JS8 calling frequencies may be outside those segments.
- **Passing messages for unlicensed people** is covered by [47 CFR 97.115](https://www.law.cornell.edu/cfr/text/47/97.115). It is more restricted when the other station is in another country.

This is a pointer to the rules, not legal advice. Outside the US, check your own.

## 3. Set up the mesh radio

Set up the section that matches your mesh, or both.

### MeshCore

1. Open the [MeshCore flasher](https://flasher.meshcore.io) in Chrome or Edge, choose your board, and flash the **USB companion** firmware. The Bluetooth version won't work with Hamtastic.
2. Connect to it with the [MeshCore web client](https://app.meshcore.nz) over USB, and give the gateway a name such as `GATEWAY`.
3. Set the radio to match your local repeaters. The MeshCore FAQ lists 910.525 MHz, SF7, 62.5 kHz bandwidth and CR5 for the US and Canada, but use whatever your repeaters use. All four must match.
4. Add a private channel for your group in **slot 1**. Slot 0 is the public channel.
5. Add a channel with the same name and secret key to everyone's nodes. Share the key privately. Repeaters pass the messages along without needing it.
6. Send a test text on that channel from a personal node and check that the gateway receives it.
7. **Close the web client.** Only one program can use the USB port.

### Meshtastic

1. Flash the radio with the [Meshtastic flasher](https://flasher.meshtastic.org), then set your region in the Meshtastic app.
2. Use the same modem preset as your local mesh.
3. **Leave the primary channel (0) alone.** Its name sets the frequency, so renaming it can move you off the frequency your local mesh uses.
4. Add a **secondary** channel for your group, such as channel 1, with its own name and key.
5. Share that channel with everyone's nodes by QR code, choosing to **add** it rather than replace their channels.
6. Send a test text on that channel from a personal node and check that the gateway receives it.
7. Disconnect the app or web client from the gateway.

## 4. Set up JS8Call-improved

Get [JS8Call-improved](https://github.com/JS8Call-improved/JS8Call-improved). The original JS8Call isn't supported.

In its settings:

| Setting | Value | Why |
| --- | --- | --- |
| My Callsign | Your callsign | Hamtastic reads it from here |
| Enable TCP Server API | On | How Hamtastic connects |
| Accept TCP Requests | On | Lets Hamtastic send |
| TCP Server Hostname, Port | `127.0.0.1`, `2442` | The defaults Hamtastic expects |
| Turn autoreply on at startup | On | Autoreply sends the confirmations |
| Ask for confirmation before sending autoreply transmissions | Off | Otherwise each confirmation waits for a click |
| Idle timeout - disable autoreply after | `Disabled` | Otherwise confirmations stop when nobody touches the computer |
| Transmitter (TX) off at startup | Off | Otherwise nothing is sent after a restart |

Then, in the main window:

1. Turn on **TX** and **AUTO**.
2. Tune both gateways to the same dial frequency, and choose the same [speed](#choose-a-speed) at both.
3. Set the computer's clock to update automatically. JS8 only decodes when both clocks agree to within a couple of seconds.
4. Keep the outgoing message box empty. JS8Call holds Hamtastic's messages while something is typed there.

### Choose a speed

JS8Call's **Mode** menu sets how fast it sends. Hamtastic works with any of these, with nothing to change.

| Mode menu | Each piece takes | Sensitivity compared with Normal |
| --- | --- | --- |
| JS8 Slow | 30 seconds | 3 dB better |
| JS8 Normal | 15 seconds | |
| JS8 Fast | 10 seconds | 2 dB worse |
| JS8 40 (once called Turbo) | 6 seconds | 6 dB worse |

Do the first test on **Normal**, then switch both ends to **Fast**. If messages stop being confirmed, go back to Normal.

JS8Call already compresses text using a built-in list of common words, so plain words are the shortest thing to send. Abbreviations such as `WTR` for `WATER` can take longer, because they aren't on the list.

### NVIS: covering the local area

NVIS sends the signal nearly straight up, so it comes back down over everything within roughly 300 miles, with no gap close in. It's how two gateways in the same region reach each other over hills and woods.

It's mostly the **antenna**, not a JS8Call mode:

- Use a horizontal wire dipole for 40 m or 80 m, only about 10 to 25 feet up. Use the same kind at both ends.
- Don't use a vertical or a whip standing straight up. They send very little upward.

**The band has to follow the sun.** A frequency that's too high goes through into space instead of coming back.

| Time | Band | JS8 frequency |
| --- | --- | --- |
| Day | 40 m | 7.078 MHz |
| Night, and often early morning | 80 m | 3.578 MHz |

Hamtastic can do this for you. At **both** gateways, set **HF band** on the dashboard to **Day and night, automatic**. In Settings, give both the same frequencies and times. Times are in UTC, so both change together. The defaults, 14:00 to 21:00 UTC, suit winter in the eastern US; lengthen the day in summer.

- **The antenna must be right for the band.** Hamtastic doesn't run an antenna tuner, and transmitting into the wrong antenna can damage a small radio like the (tr)uSDX.
- The (tr)uSDX must be the version that covers 80 m.
- With a one-band antenna, choose **Day band** or **Night band**, or leave it on **Set in JS8Call**.
- It changes band once at each switch, and never while transmitting. You can still tune by hand in between.

#### With a linked dipole

The radio changes band by itself. You change the links, then tell Hamtastic. Do this at each gateway:

1. Wait until the dashboard says **Change the antenna**. Don't change the links before that, because the radio may still transmit on the old band.
2. Turn the radio off, then change the links on both sides of the dipole.
3. Turn the radio on, open the dashboard on your phone, and press **Antenna is set for 80 m** (or 40 m).

Until you press it, messages wait in the queue and JS8Call's autoreply is off. The other gateway gets no confirmations from you in that time, so its messages may show as unconfirmed. After two hours a waiting message is marked **Not confirmed**, and you can replay it from the dashboard.

- **It can't check the antenna.** It only knows what you told it.
- **It isn't a safety switch.** If something else in JS8Call keys the radio during the wait, such as a heartbeat or someone pressing Send, Hamtastic stops it, but the radio can key for a moment first. With the one-cable (tr)uSDX, it doesn't key at all. Always turn the radio off before you touch the antenna.
- If you tune to another band by hand, Hamtastic doesn't ask about the antenna.
- Confirming also clears any text left in JS8Call's message box, because it would block the queue.
- If your antenna covers both bands without changes, such as a fan dipole, turn off **I change the antenna by hand** in Settings.

### Rig settings

Hamtastic never talks to the HF rig. JS8Call does, so get CAT, PTT and audio working there first, in its radio and audio settings. These are the rigs we use:

#### Icom IC-705

It has a sound card and CAT built in, so one micro-USB data cable does it all. On Windows, install Icom's USB driver first.

| On the radio | Set to |
| --- | --- |
| Mode | USB-D (USB with DATA on) |
| DATA MOD | USB |
| USB SEND, USB Keying | OFF, because PTT goes over CAT |

| In JS8Call | Set to |
| --- | --- |
| Rig | Icom IC-705 |
| Serial port | The one named **Serial Port A (CI-V)**. Port B isn't used. |
| PTT method | CAT |
| Mode | Data/Pkt |
| Sound input and output | The radio's USB audio device |

- If CAT fails, check that the baud rate matches, then try the other setting of **CI-V USB Echo Back** on the radio.
- It gives 5 W on its battery and 10 W on 13.8 V. Use external power for a gateway.

#### Xiegu G90

It has no sound card or USB audio, so it needs an interface such as a DE-19 or Digirig, plus the CAT cable.

| On the radio | Set to |
| --- | --- |
| Mode | U-D, chosen on the radio. In plain USB it can key up with no output. |
| Input source | LINE |
| AUX IN volume | About 8, then adjust |
| AUX OUT volume | About 15, then adjust |
| Power | 10 W or so |

| In JS8Call | Set to |
| --- | --- |
| Rig | Xiegu G90 |
| Baud rate | 19200 |
| Mode | None, so JS8Call leaves the radio in U-D |
| PTT method | CAT, or RTS if your interface keys that way |
| Sound input and output | The interface's USB audio device |

- **If it sticks in transmit** with a Digirig, set Force Control Lines to **Low** for both RTS and DTR when using CAT PTT.
- Don't run it at its full 20 W. JS8 transmits continuously for each frame, which heats the finals.

#### uSDX and (tr)uSDX

There are several versions, so check which one you have. The **(tr)uSDX** is DL2MAN's design, with a micro-USB port. Others are sold as uSDX or uSDX+.

The **(tr)uSDX** can work two ways:

- **One micro-USB cable** for everything, on Linux or a Raspberry Pi. It needs radio firmware 2.00t or later. In the Pi installer, choose (tr)uSDX, then "Over the same USB cable". It sets up everything in JS8Call, so skip the table below.
- **A USB sound card** and audio cables, as well as the micro-USB cable.

Every other **uSDX** needs the sound card.

| In JS8Call | (tr)uSDX | uSDX, uSDX+ |
| --- | --- | --- |
| Rig | DL2MAN (tr)uSDX | Kenwood TS-480 |
| Baud rate | 115200, or 38400 on older firmware | 38400 |
| Force Control Lines | DTR **High**, RTS **Low** | Leave alone |
| Mode | None | None |
| PTT method | CAT | CAT, but see below |
| Sound input and output | The USB sound card | The USB sound card |

On the radio, choose **USB** mode.

**With one cable:**

- The audio is 8-bit, so weak signals won't decode as well as with a good sound card.
- The radio's own speaker is silent while it's running.
- In JS8Call, the sound input is `truSDX_receive` and the output is `truSDX_transmit`. The serial port is `/run/user/1000/hamtastic-trusdx`, not the radio's own port.
- If you turn the radio's tuning knob, JS8Call can take 15 seconds to notice.
- It stops any transmission that runs over 60 seconds.
- If JS8Call shows no signals, look in `~/.cache/hamtastic-trusdx.log`. "No audio from the radio" usually means older firmware.

**All versions:**

- **If a uSDX or uSDX+ tunes but won't transmit,** its CAT connection may not support keying. Use RTS with an interface that keys the radio, such as a Digirig with a uSDX cable, or turn on VOX in the radio's menu and choose VOX in JS8Call.
- **If CAT fails,** try 2 stop bits, or choose **Hamgeek uSDX** as the rig.
- It puts out about 5 W, and it's a small radio to run hard. Feel the case during long messages and let it cool if it gets hot.

#### All rigs

- Lower the computer's output level until the rig's ALC barely moves.
- The rig and the mesh radio both appear as serial ports. Always set the mesh radio's `port` in `config.toml`, or Hamtastic may open the rig's port by mistake.
- The two ends can run different power. If one end hears well but isn't heard, raise its power or improve its antenna before changing anything in Hamtastic.

### Test JS8Call by itself

From gateway A, send `<B's callsign> MSG TEST`. Gateway B should reply with an ACK by itself. If it doesn't, fix that before going on.

## 5. Install Hamtastic

### Windows

Install [Python](https://www.python.org/downloads/) and [Git](https://git-scm.com/downloads), then in PowerShell:

```
git clone https://github.com/TheWatchMker/Hamtastic
cd Hamtastic
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy config.example.toml config.toml
```

### Linux or Raspberry Pi

```
sudo apt install git python3-venv
git clone https://github.com/TheWatchMker/Hamtastic
cd Hamtastic
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp config.example.toml config.toml
sudo usermod -aG dialout $USER
```

The last line lets you use USB radios. Log out and back in for it to take effect.

## 6. Write config.toml

First find the mesh radio's port. Unplug it, run this, plug it in, and run it again. The new entry is your radio.

```
.venv\Scripts\python -m serial.tools.list_ports        (Windows)
ls /dev/serial/by-id/                                  (Linux)
```

On Windows it looks like `COM5`. On Linux, use the full `/dev/serial/by-id/...` path, because `/dev/ttyUSB0` can change between restarts.

Edit `config.toml` so the radio sections look like one of these:

**MeshCore only**

```toml
[meshtastic]
enabled = false

[meshcore]
enabled = true
port = "COM5"
```

**Meshtastic only**

```toml
[meshtastic]
enabled = true
port = "COM5"

[meshcore]
enabled = false
```

**Both**

```toml
[meshtastic]
enabled = true
port = "COM5"

[meshcore]
enabled = true
port = "COM6"
```

Each section can appear only once in the file, so change the ones already there.

**To use the dashboard from your phone**, also change:

```toml
[web]
host = "0.0.0.0"
port = 8073
password = "choose-a-password"
```

The connection isn't encrypted, so use this only on your own network and never open the port to the internet.

## 7. Start it and choose your settings

Start JS8Call first, then Hamtastic:

```
.venv\Scripts\python -m hamtastic        (Windows)
.venv/bin/python -m hamtastic            (Linux)
```

Open <http://localhost:8073>. From a phone, use `http://<computer's address>:8073`; any user name works with your password.

The top of the page should show your callsign, with your mesh and JS8Call **connected**. If not, see [Troubleshooting](#12-troubleshooting).

Open **Settings** and set:

| Setting | What to enter |
| --- | --- |
| Your callsign | Leave blank to use JS8Call's |
| Default HF destination | **The other gateway's callsign** |
| Groups to relay | Any JS8Call groups you also want, such as `@MYGROUP`. Can be blank. |
| MeshCore channel, Meshtastic channel | Your private channel |
| JS8Call prefix | `HF`, unless you want something else |
| Automatic resends, Wait for confirmation | 2 and 10 minutes are good starting points |
| Relayed HF messages per hour | The most Hamtastic sends for mesh users in an hour |

Save. **Transmit on HF** stays off until the test.

> Check the channel. Only that channel can use HF, so if it's a public one, any stranger in range can transmit under your callsign.

## 8. First test

Use a dummy load or low power, with an operator at each end.

1. At both gateways, turn on **Transmit on HF**.
2. From a personal node at end A, send on the private channel:

   ```
   HF: test
   ```

3. Dashboard A shows the text arriving, then **Sending now**, then **Sent, awaiting confirmation**.
4. Gateway B decodes it and puts it on its mesh. Nodes there show `<A's callsign>: TEST -<sender>`.
5. Gateway B's JS8Call sends an ACK, and dashboard A changes to **Confirmed**.
6. Do the same from end B.

Allow a few minutes. JS8 sends in 15-second pieces on Normal, so even a short text takes several.

## 9. Everyday use

### What people send from their nodes

| Text on the private channel | Where it goes |
| --- | --- |
| `HF: dinner at 6` | The default destination |
| `HF K1ABC: dinner at 6` | A specific station |
| `HF @MYGROUP: net tonight` | A JS8Call group |
| `dinner at 6` | Stays on the local mesh |

Things to tell them:

- Keep it short. Every few words adds another piece: 15 seconds on Normal, 10 on Fast. Use real words, not abbreviations.
- It arrives in capitals, without emoji.
- Send it on the private channel. Direct messages to the gateway aren't relayed.
- There is no reply on their node to say it was delivered. The gateway's dashboard shows that.

### What the statuses mean

| Status | Meaning |
| --- | --- |
| Waiting to send | Queued. The reason is shown next to it. |
| Sending now | On the air |
| Sent, awaiting confirmation | Transmitted, no reply yet |
| Confirmed | The other gateway has it, or for Meshtastic, at least one node heard it. It doesn't mean a person read it. |
| Sent, can't be confirmed | Groups, FLdigi and MeshCore have no confirmation |
| Not confirmed | Resends ran out, it waited over two hours, or it was cancelled |
| Not relayed | Heard but not passed on. The reason is shown. |

Press **Replay** to send a message again. Set **Show** to **Not confirmed** to find the ones that need it.

### The two switches

- **Transmit on HF:** turn it off whenever no operator is present. Messages wait up to two hours.
- **Relay all HF traffic:** passes every text JS8Call hears to your mesh, not just yours. It can be a lot, and it uses the shared airtime on your local mesh.

### Updating

Stop Hamtastic, then:

```
git pull
.venv\Scripts\python -m pip install -r requirements.txt        (Windows)
.venv/bin/pip install -r requirements.txt                      (Linux)
```

Your messages and settings are in `hamtastic.db`, and updating leaves it alone. Copy that file to back them up.

## 10. Start automatically

Hamtastic remembers the **Transmit on HF** switch. If you start it automatically with that switch on, it can transmit as soon as the computer boots.

**Raspberry Pi:** the one-line installer already does this.

**Other Linux:** follow [Run at boot](../README.md#run-at-boot-linux) in the README.

**Windows:** save this as `hamtastic.bat`, changing the folder to match yours. Press Win+R, enter `shell:startup`, and put the file there.

```
cd /d C:\Users\you\Hamtastic
.venv\Scripts\python -m hamtastic
```

JS8Call has to be running too. Hamtastic connects whenever it appears.

## 11. FLdigi (optional)

FLdigi lets you use other modes, such as PSK31 or Olivia. It has no confirmation, so use JS8Call for the main link.

1. In `config.toml`, set `enabled = true` under `[fldigi]`.
2. In FLdigi, choose the mode and frequency, and set the squelch so noise doesn't print as text.
3. From a node, send `FL: hello`.

Incoming lines reach the mesh only if they contain your callsign or one of your groups. Hamtastic never sends through JS8Call and FLdigi at the same moment, but it doesn't change the rig's frequency between them.

## 12. Troubleshooting

| Problem | Try this |
| --- | --- |
| **JS8Call disconnected** | Is it running? Are both TCP settings on, and is the port 2442? |
| **MeshCore disconnected** | Is it the USB companion firmware? Is the port right? Close the web client, and unplug and replug the radio. |
| **Meshtastic disconnected** | Check the port. Close any app or web client using it over USB. |
| **Permission denied** on Linux | Run the `usermod` line from step 5, then log out and back in. |
| **The rig keys up with no power** | Check its data mode: USB-D on the IC-705, U-D on the G90. Then check the audio device and level. |
| **The rig keys when Hamtastic starts** | It is opening the CAT cable's port. Set the mesh radio's `port` in `config.toml`. |
| **Nothing shows when someone texts** | They're on a different channel, out of range, or using different radio settings from the gateway. |
| **Not relayed: No HF prefix** | The text has to start with `HF:`, including the colon. |
| **Not relayed: Not on the relay channel** | They sent it on another channel or as a direct message, or the wrong channel is chosen in Settings. |
| **Not relayed: No destination** | Set **Default HF destination**. |
| **Waiting to send: HF transmit is off** | Turn on the switch. |
| **Waiting to send: Hourly limit reached** | Wait, or raise the limit in Settings. |
| **JS8Call did not transmit** | Turn on TX and clear the outgoing message box. |
| **Sent but never confirmed** | Can the other end decode you? Check frequency, both clocks, and that its AUTO is on. Repeat [Test JS8Call by itself](#test-js8call-by-itself). |
| **HF text heard but not on the mesh** | It has to be addressed to your callsign or a group in Settings. |
| **Dashboard won't open from a phone** | Set `host` and `password` in step 6, and allow Python through the computer's firewall. |

If you're stuck, open an [issue](https://github.com/TheWatchMker/Hamtastic/issues) with the message's status from the dashboard and what the terminal printed. The terminal output can include callsigns, so check it before posting.
