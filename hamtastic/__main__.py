"""Run with: python -m hamtastic [--config config.toml]"""
import argparse
import logging
import tomllib
from functools import partial
from pathlib import Path

from waitress import serve

from . import trusdx
from .bridge import Bridge
from .links import FldigiLink, JS8CallLink, MeshCoreLink, MeshLink
from .store import Store
from .web import create_app


def load_config(path):
    if not path.exists():
        logging.info("No %s, using defaults", path)
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def main():
    parser = argparse.ArgumentParser(prog="hamtastic", description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    config = load_config(args.config)
    mesh, meshcore, js8call, fldigi, web = (
        config.get(k, {}) for k in ("meshtastic", "meshcore", "js8call", "fldigi", "web"))
    host, port, password = web.get("host", "127.0.0.1"), web.get("port", 8073), web.get("password", "")
    if host not in ("127.0.0.1", "localhost", "::1") and not password:
        parser.error("set a [web] password before opening the dashboard to your network: "
                     "anyone who can reach it can transmit")

    if meshcore.get("enabled", False):
        if not meshcore.get("port"):
            parser.error("set the [meshcore] port")
        if mesh.get("enabled", True) and not mesh.get("port"):
            parser.error("with both mesh radios on USB, set the [meshtastic] port too")

    bridge = Bridge(Store(config.get("database", "hamtastic.db")))
    bridge.hold_file = trusdx.HOLD_FILE
    if mesh.get("enabled", True):
        bridge.mesh = MeshLink(mesh.get("port", ""), partial(bridge.on_mesh_text, "mesh"))
    if meshcore.get("enabled", False):
        bridge.meshcore = MeshCoreLink(meshcore["port"], partial(bridge.on_mesh_text, "meshcore"))
    if js8call.get("enabled", True):
        bridge.js8call = JS8CallLink(js8call.get("host", "127.0.0.1"), js8call.get("port", 2442),
                                     bridge.on_directed)
    if fldigi.get("enabled", False):
        bridge.fldigi = FldigiLink(fldigi.get("host", "127.0.0.1"), fldigi.get("port", 7362),
                                   bridge.on_fldigi_line)
    bridge.start()
    logging.info("Dashboard: http://%s:%s", host, port)
    serve(create_app(bridge, password), host=host, port=port, threads=4)


if __name__ == "__main__":
    main()
