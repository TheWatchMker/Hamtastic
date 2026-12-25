#!/usr/bin/env bash
# Sets up a Hamtastic gateway on a Raspberry Pi:
#
#   curl -fsSL https://raw.githubusercontent.com/TheWatchMker/Hamtastic/main/install.sh | bash
#
# Run it again to update. Your settings and messages are kept.
# To answer the questions again: bash ~/Hamtastic/install.sh --setup
# To remove it: bash ~/Hamtastic/install.sh --uninstall
set -euo pipefail

REPO=${HAMTASTIC_REPO:-https://github.com/TheWatchMker/Hamtastic}
DIR=$HOME/Hamtastic
JS8_DIR=$HOME/.local/opt/js8call
JS8_INI=${XDG_CONFIG_HOME:-$HOME/.config}/JS8Call.ini
AUTOSTART=${XDG_CONFIG_HOME:-$HOME/.config}/autostart/js8call.desktop
SERVICE=/etc/systemd/system/hamtastic.service

# The JS8Call-improved release this was tested with, checked after downloading
JS8_VERSION=v3.0.3
JS8_SHA256=003b7e6f41abc702710051e648d3c673110fe31e8f275bbfa9508f560672b8a4
JS8_URL=https://github.com/JS8Call-improved/JS8Call-improved/releases/download/$JS8_VERSION/JS8Call-$JS8_VERSION-aarch64.AppImage

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
note() { printf '  %s\n' "$*"; }
die() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }

# This script arrives on standard input, so questions go to the terminal.
ask() { # ask VARIABLE "Question" [default]
    local answer_
    read -r -p "$2${3:+ [$3]}: " answer_ </dev/tty || die "no answer given"
    printf -v "$1" '%s' "${answer_:-${3:-}}"
}
yes_to() { # yes_to "Question" (Enter means yes)
    local reply
    ask reply "$1" "Y/n"
    [[ $reply != [Nn]* ]]
}

serial_ports() { # a name for each USB serial port that survives a restart
    local tty link best
    for tty in /dev/ttyUSB* /dev/ttyACM*; do
        [[ -e $tty ]] || continue
        best=$tty
        for link in /dev/serial/by-path/* /dev/serial/by-id/*; do
            [[ -e $link && $(readlink -f "$link") == "$tty" ]] && best=$link
        done
        echo "$best"
    done
}

choose_port() { # choose_port VARIABLE "What it's for" [port already taken]
    local ports port i reply
    while true; do
        ports=()
        while read -r port; do
            [[ $port == "${3:-}" || ($1 == mesh_port && ${port,,} == *icom*) ]] || ports+=("$port")
        done < <(serial_ports)
        say "Which one is $2?"
        for i in "${!ports[@]}"; do note "$((i + 1))) ${ports[i]##*/}"; done
        ((${#ports[@]})) || note "(no USB serial devices found)"
        note "Not sure? Unplug it, press r, plug it back in, and press r again."
        ask reply "Number, r to look again, or s to skip" "$( ((${#ports[@]} == 1)) && echo 1 || true)"
        case $reply in
            s | S) printf -v "$1" ''; return ;;
            '' | *[!0-9]*) ;;
            *) if ((10#$reply >= 1 && 10#$reply <= ${#ports[@]})); then
                   printf -v "$1" '%s' "${ports[10#$reply - 1]}"
                   return
               fi ;;
        esac
    done
}

uninstall() {
    say "Removing Hamtastic"
    sudo systemctl disable --now hamtastic 2>/dev/null || true
    sudo rm -f "$SERVICE"
    sudo systemctl daemon-reload
    rm -f "$AUTOSTART"
    rm -rf "$JS8_DIR"
    note "It no longer starts by itself, and the JS8Call it installed is gone."
    note "Your messages and settings are still in $DIR. Delete that folder if you don't want them."
    note "JS8Call's own settings are still in $JS8_INI."
}

install_js8call() {
    if [[ $(cat "$JS8_DIR/version" 2>/dev/null) != "$JS8_VERSION" ]]; then
        say "Installing JS8Call-improved $JS8_VERSION"
        local tmp
        tmp=$(mktemp -d "$HOME/.js8call-download.XXXXXX")
        curl -fL --retry 3 --progress-bar -o "$tmp/js8call" "$JS8_URL" || { rm -rf "$tmp"; die "couldn't download JS8Call"; }
        echo "$JS8_SHA256  $tmp/js8call" | sha256sum -c --quiet || { rm -rf "$tmp"; die "the JS8Call download is damaged"; }
        chmod +x "$tmp/js8call"
        # Unpacked, it doesn't need FUSE, which newer systems leave out.
        (cd "$tmp" && ./js8call --appimage-extract >/dev/null) || { rm -rf "$tmp"; die "couldn't unpack JS8Call"; }
        mkdir -p "$(dirname "$JS8_DIR")"
        rm -rf "$JS8_DIR"
        mv "$tmp/squashfs-root" "$JS8_DIR"
        rm -rf "$tmp"
        echo "$JS8_VERSION" >"$JS8_DIR/version"
    fi
    cat >"$JS8_DIR/start.sh" <<'EOF'
#!/bin/bash
# Starts JS8Call, and starts it again if it crashes. Closing it normally ends this too.
here=$(cd "$(dirname "$0")" && pwd)
sleep "${1:-0}"
cd "$HOME/Hamtastic" || exit
if grep -q '^\[trusdx\]' config.toml 2>/dev/null; then
    # One-cable (tr)uSDX: this carries its CAT and audio. It has to be ready before JS8Call.
    link=/run/user/$(id -u)/hamtastic-trusdx
    rm -f "$link"; mkdir -p "$HOME/.cache"
    while true; do .venv/bin/python -m hamtastic.trusdx; sleep 5; done >"$HOME/.cache/hamtastic-trusdx.log" 2>&1 &
    helper=$!
    trap 'kill $helper; pkill -TERM -f "[h]amtastic.trusdx"' EXIT
    for _ in {1..20}; do [[ -e $link ]] && break; sleep 1; done
fi
export QT_QPA_PLATFORM=xcb
until "$here/AppRun"; do sleep 10; done
EOF
    chmod +x "$JS8_DIR/start.sh"
    local folder
    for folder in "$AUTOSTART" "$HOME/.local/share/applications/js8call.desktop"; do
        mkdir -p "$(dirname "$folder")"
        cat >"$folder" <<EOF
[Desktop Entry]
Type=Application
Name=JS8Call
Exec=$JS8_DIR/start.sh $([[ $folder == "$AUTOSTART" ]] && echo 5 || echo 0)
Icon=$JS8_DIR/js8call.svg
Categories=HamRadio;
EOF
    done
}

configure() { # first install, or --setup
    local callsign grid other mesh mesh_port rig=other rig_port reply password python=$DIR/.venv/bin/python

    say "A few questions"
    while true; do
        ask callsign "Your callsign"
        callsign=${callsign^^}
        [[ $callsign =~ ^[A-Z0-9/]{3,12}$ && $callsign =~ [0-9] && $callsign =~ [A-Z] ]] && break
        note "That doesn't look like a callsign."
    done
    while true; do
        ask grid "Your grid square, such as FM29"   # JS8Call won't start up fully without one
        grid=${grid^^}
        [[ $grid =~ ^[A-R]{2}[0-9]{2}([A-X]{2})?$ ]] && break
        note "A grid square is two letters and two numbers, like FM29."
    done
    while true; do
        ask other "The other gateway's callsign (Enter to skip)"
        [[ -z $other || ${other^^} =~ ^[A-Z0-9/]{3,12}$ ]] && break
    done

    say "Which mesh radio is plugged into this Pi?"
    note "1) Meshtastic"
    note "2) MeshCore (USB companion firmware)"
    while true; do
        ask mesh "Number" 1
        [[ $mesh == [12] ]] && break
    done
    choose_port mesh_port "the mesh radio"

    if ((WITH_JS8CALL)); then
        say "Which HF rig?"
        note "1) Icom IC-705"
        note "2) Xiegu G90"
        note "3) (tr)uSDX"
        note "4) uSDX or uSDX+ (the other versions)"
        note "5) Something else (set it up in JS8Call yourself)"
        while true; do
            ask rig "Number" 1
            [[ $rig == [1-5] ]] && break
        done
        rig_port=
        rig=$(cut -d' ' -f"$rig" <<<"ic705 g90 trusdx usdx other")
        if [[ $rig == ic705 ]]; then
            # The IC-705 has two ports. The first one, if00, is for rig control.
            rig_port=$(serial_ports | grep -i 'icom.*705.*if00' | head -n1 || true)
        fi
        if [[ $rig != other && -z $rig_port ]]; then
            choose_port rig_port "the HF rig's CAT cable" "$mesh_port"
        fi
        if [[ $rig == trusdx && -n $rig_port ]]; then
            say "How does the (tr)uSDX's sound reach this Pi?"
            note "1) Over the same USB cable (needs radio firmware 2.00t or later)"
            note "2) Through a USB sound card"
            while true; do
                ask reply "Number" 1
                [[ $reply == [12] ]] && break
            done
            if [[ $reply == 1 ]]; then
                rig=trusdx-usb
            fi
        fi
        pkill -f "$JS8_DIR/" 2>/dev/null && sleep 2 || true
        if [[ $("$python" -m hamtastic.js8setup "$JS8_INI" "$callsign" "$grid" --rig "$rig" --port "$rig_port" --audio) == NO_AUDIO ]]; then
            AUDIO_NOTE=1
        fi
    fi

    password=$("$python" -c 'import secrets; print("-".join("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(4)) for _ in range(3)))')
    (umask 077 && cat >"$DIR/config.toml" <<EOF
# Written by install.sh. See config.example.toml for everything you can set.

[meshtastic]
enabled = $([[ $mesh == 1 && -n $mesh_port ]] && echo true || echo false)
port = "$([[ $mesh == 1 ]] && echo "$mesh_port" || true)"

[meshcore]
enabled = $([[ $mesh == 2 && -n $mesh_port ]] && echo true || echo false)
port = "$([[ $mesh == 2 ]] && echo "$mesh_port" || true)"

[web]
host = "0.0.0.0"
port = 8073
password = "$password"
$([[ $rig == trusdx-usb ]] && printf '\n[trusdx]\nport = "%s"' "$rig_port" || true)
EOF
    )
    [[ -n $mesh_port ]] || MESH_NOTE=1
    # Slot 1 is where the guide puts the private channel; slot 0 is usually public.
    "$python" - "$callsign" "$other" <<'EOF'
import sys
from hamtastic.store import Store
from hamtastic.web import clean_settings
store = Store("hamtastic.db")
changes = {"callsign": sys.argv[1], "default_to": sys.argv[2], "mesh_channel": 1, "meshcore_channel": 1}
for key, value in changes.items():
    try:
        store.save_settings(clean_settings({key: value}, store.settings()))
    except ValueError as e:
        print(f"  {e}. Set it on the dashboard instead.")
EOF
}

box_power() { # Raspberry Pi 5 settings for running from a built-in 5 V converter
    local model reply file
    model=$(tr -d '\0' 2>/dev/null <"${HAMTASTIC_MODEL_FILE:-/proc/device-tree/model}" || true)
    [[ $model == *"Raspberry Pi 5"* ]] && command -v rpi-eeprom-config >/dev/null || return 0
    say "Is this Pi 5 in a box, fed by its own 5 V converter rated 5 A or more?"
    note "Answer no if it uses a USB-C power supply."
    ask reply "Built-in converter" "y/N"
    [[ $reply == [Yy]* && $reply != "y/N" ]] || return 0
    file=$(mktemp)
    # The converter can't tell the Pi how much it supplies, so without PSU_MAX_CURRENT the
    # Pi limits its USB ports. POWER_OFF_ON_HALT turns off the 3.3 V pin at shutdown.
    # shellcheck disable=SC2024
    if sudo rpi-eeprom-config >"$file" && grep -q '^\[all\]' "$file"; then
        sed -i -e '/^POWER_OFF_ON_HALT=/d' -e '/^PSU_MAX_CURRENT=/d' "$file"
        printf '[all]\nPOWER_OFF_ON_HALT=1\nPSU_MAX_CURRENT=5000\n' >>"$file"
        if sudo rpi-eeprom-config --apply "$file" >/dev/null; then
            note "Power settings saved. They take effect after a restart."
        else
            note "Couldn't save the power settings. The guide shows how to do it by hand."
        fi
    else
        note "Couldn't read the power settings. The guide shows how to do it by hand."
    fi
    rm -f "$file"
}

main() {
    [[ $(uname -s) == Linux ]] || die "this installer is for Raspberry Pi OS. See docs/HOWTO.md for Windows."
    ((EUID)) || die "run this as your normal user, without sudo. It asks for your password when it needs it."
    command -v apt-get >/dev/null || die "this installer needs Raspberry Pi OS or another Debian-based system"
    [[ ${1:-} == --uninstall ]] && { uninstall; return; }
    { : </dev/tty; } 2>/dev/null || die "run this in a terminal, so it can ask you a few questions"

    WITH_JS8CALL=1 AUDIO_NOTE=0 MESH_NOTE=0
    local reason=
    if [[ $(dpkg --print-architecture) != arm64 ]]; then
        reason="JS8Call-improved needs the 64-bit Raspberry Pi OS"
    elif dpkg --compare-versions "$(getconf GNU_LIBC_VERSION | cut -d' ' -f2)" lt 2.39; then
        reason="JS8Call-improved needs a newer Raspberry Pi OS (Trixie, based on Debian 13)"
    elif ! compgen -G '/usr/share/*sessions/*.desktop' >/dev/null; then
        reason="JS8Call needs the desktop version of Raspberry Pi OS, not Lite"
    fi
    if [[ -n $reason ]]; then
        say "$reason."
        note "The simplest fix is a fresh card with Raspberry Pi OS (64-bit) from Raspberry Pi Imager."
        note "Or I can install Hamtastic alone, to use with a JS8Call you set up yourself."
        yes_to "Install Hamtastic alone?" || exit 0
        WITH_JS8CALL=0
    fi

    say "Installing Hamtastic. You may be asked for this Pi's password."
    sudo apt-get update -qq
    sudo apt-get install -y -qq git curl python3-venv pulseaudio-utils libusb-1.0-0 libegl1 libgl1 libx11-xcb1 >/dev/null
    "$(command -v python3)" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || die "Hamtastic needs Python 3.11 or newer. Update Raspberry Pi OS."

    if [[ -d $DIR/.git ]]; then
        git -C "$DIR" pull --ff-only --quiet || die "couldn't update $DIR. Have you changed files in it?"
    elif [[ -e $DIR ]]; then
        die "$DIR already exists and isn't a copy of Hamtastic. Rename it and try again."
    else
        git clone --quiet "$REPO" "$DIR"
    fi
    cd "$DIR"
    note "Installing Python packages. This can take a few minutes."
    [[ -x .venv/bin/python ]] || python3 -m venv .venv
    .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt

    ((WITH_JS8CALL)) && install_js8call
    local fresh=0
    if [[ ${1:-} == --setup && -e config.toml ]]; then
        mv config.toml config.toml.old
    fi
    if [[ ! -e config.toml ]]; then
        fresh=1
        configure
    fi

    say "Setting it to start by itself"
    sudo usermod -aG dialout "$USER"
    sudo tee "$SERVICE" >/dev/null <<EOF
[Unit]
Description=Hamtastic
After=network.target

[Service]
User=$USER
SupplementaryGroups=dialout
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python -m hamtastic
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
    sudo systemctl daemon-reload
    sudo systemctl enable --quiet hamtastic
    sudo systemctl restart hamtastic
    if ((WITH_JS8CALL && fresh)) && command -v raspi-config >/dev/null; then
        # JS8Call is a desktop program, so the Pi has to log in to its desktop.
        sudo raspi-config nonint do_boot_behaviour B4 || note "Turn on desktop auto-login in raspi-config yourself."
        if yes_to "Turn on remote desktop (VNC), to see this Pi's screen from another computer?"; then
            sudo raspi-config nonint do_vnc 0 || note "Couldn't turn on VNC. Try it in raspi-config."
        fi
    fi

    ((fresh)) && box_power

    say "Done"
    note "Dashboard: http://$(hostname).local:8073"
    if ((fresh)); then
        note "User name: anything    Password: $(sed -n 's/^password = "\(.*\)"/\1/p' config.toml)"
        note "(The password is saved in $DIR/config.toml.)"
        ((MESH_NOTE)) && note "- No mesh radio chosen. Add its port to $DIR/config.toml, set enabled = true, and restart."
        if ((WITH_JS8CALL)); then
            if ((AUDIO_NOTE)); then
                note "- Couldn't tell which sound card is the rig's. Choose it in JS8Call: File > Settings > Audio."
            else
                note "- Check the rig's sound card in JS8Call: File > Settings > Audio."
            fi
            note "- In JS8Call, set the frequency."
            note "- JS8Call starts with transmit and autoreply on at every boot. Always have an antenna or dummy load connected."
        fi
        note "- Transmit on HF is off. Turn it on from the dashboard when you're ready to test."
        note "- Next: $REPO/blob/main/docs/HOWTO.md#8-first-test"
        if ((WITH_JS8CALL)) && yes_to "Restart the Pi now to finish?"; then sudo reboot; fi
    elif ((WITH_JS8CALL)); then
        note "Updated. Restart the Pi, or close and reopen JS8Call, to use any new version of it."
    fi
}

main "$@"
