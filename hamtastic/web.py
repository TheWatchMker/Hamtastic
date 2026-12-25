"""The dashboard and its JSON API."""
import hmac
import re
from pathlib import Path

from flask import Flask, Response, jsonify, request

from .bridge import GROUP, MESHES, NAMES, is_station

PAGE = Path(__file__).with_name("dashboard.html")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def clean_settings(changes, current):
    """Validate settings from the dashboard. Raises ValueError with a readable reason."""
    clean = {}
    for key, value in changes.items():
        if key in ("hf_enabled", "all_traffic", "antenna_by_hand"):
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
        elif key == "groups":
            words = value if isinstance(value, list) else str(value).replace(",", " ").split()
            value = list(dict.fromkeys("@" + str(g).strip().upper().lstrip("@") for g in words))
            bad = [g for g in value if not GROUP.fullmatch(g)]
            if bad:
                raise ValueError(f"{bad[0]} is not a valid group name")
        elif key in ("callsign", "default_to"):
            value = str(value).strip().upper()
            if value and not (is_station(value) or key == "default_to" and GROUP.fullmatch(value)):
                raise ValueError(f"{value} is not a callsign" + (" or @GROUP" if key == "default_to" else ""))
        elif key.endswith("_prefix"):
            value = str(value).strip().upper()
            if not value.isalnum():
                raise ValueError("A prefix must be letters or numbers")
        elif key == "band_mode":
            if value not in ("manual", "day", "night", "auto"):
                raise ValueError("Choose manual, day, night or auto")
        elif key in ("day_start", "day_end"):
            value = str(value).strip()
            if not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value):
                raise ValueError("Times look like 14:00, in UTC")
        elif key in ("mesh_channel", "meshcore_channel", "retries", "retry_minutes", "hf_per_hour",
                     "day_khz", "night_khz"):
            low, high = {"mesh_channel": (0, 7), "meshcore_channel": (0, 39), "retries": (0, 10),
                         "retry_minutes": (1, 240), "hf_per_hour": (1, 120),
                         "day_khz": (1800, 29700), "night_khz": (1800, 29700)}[key]
            try:
                value = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"{key} must be a number") from None
            if not low <= value <= high:
                raise ValueError(f"{key} must be between {low} and {high}")
        else:
            raise ValueError(f"Unknown setting {key}")
        clean[key] = value
    merged = {**current, **clean}
    if merged["js8call_prefix"] == merged["fldigi_prefix"]:
        raise ValueError("JS8Call and FLdigi need different prefixes")
    return clean


def create_app(bridge, password=""):
    app = Flask(__name__)
    store = bridge.store

    @app.before_request
    def check_access():
        if password:
            given = (request.authorization.password if request.authorization else "") or ""
            if not hmac.compare_digest(given.encode(), password.encode()):
                return Response("Password required", 401, {"WWW-Authenticate": 'Basic realm="Hamtastic"'})
        elif request.host.rsplit(":", 1)[0] not in LOCAL_HOSTS:
            return Response("Unknown host", 403)
        # Requiring JSON stops other websites from submitting forms to this one.
        if request.method == "POST" and not request.is_json:
            return jsonify(error="Send JSON"), 415

    @app.errorhandler(ValueError)
    def bad_request(e):
        return jsonify(error=str(e)), 400

    def body():
        data = request.get_json()
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        return data

    @app.get("/")
    def page():
        return Response(PAGE.read_text(encoding="utf-8"), mimetype="text/html")

    @app.get("/api/state")
    def state():
        links = {}
        for name in NAMES:
            link = getattr(bridge, name)
            links[name] = "off" if link is None else "connected" if link.connected else "disconnected"
        return jsonify(
            links=links,
            antenna_needed=bridge.antenna_needed(),
            callsign=bridge.callsign(),
            dial=bridge.js8call.dial if bridge.js8call else 0,
            js8call_version=bridge.js8call.version if bridge.js8call else "",
            transmitting=any(x and x.transmitting for x in (bridge.js8call, bridge.fldigi)),
            channels={m: getattr(bridge, m).channels() if getattr(bridge, m) else [] for m in MESHES},
            settings=store.settings(),
            messages=store.recent(),
        )

    @app.post("/api/send")
    def send():
        data = body()
        link = data.get("link")
        targets = MESHES if link == "meshes" else (link,)
        if not set(targets) <= set(NAMES):
            raise ValueError("Choose meshes, mesh, meshcore, js8call or fldigi")
        ids = [bridge.queue(t, str(data.get("to") or ""), str(data.get("text") or "")) for t in targets]
        return jsonify(ids=ids)

    @app.post("/api/messages/<int:message_id>/replay")
    def replay(message_id):
        if not store.requeue(message_id, manual=True):
            raise ValueError("That message can't be replayed right now")
        return jsonify(ok=True)

    @app.post("/api/messages/<int:message_id>/cancel")
    def cancel(message_id):
        if not store.cancel(message_id):
            raise ValueError("That message is no longer waiting")
        return jsonify(ok=True)

    @app.post("/api/antenna")
    def antenna():
        bridge.confirm_antenna(str(body().get("band") or ""))
        return jsonify(ok=True)

    @app.post("/api/settings")
    def save():
        store.save_settings(clean_settings(body(), store.settings()))
        return jsonify(store.settings())

    return app
