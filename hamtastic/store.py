"""Messages and settings, kept in SQLite so nothing is lost on a restart."""
import json
import sqlite3
import threading
import time

DEFAULTS = {
    "hf_enabled": False,      # master switch for transmitting on HF
    "all_traffic": False,     # relay every HF text heard, not just ours
    "callsign": "",           # blank = use the one set in JS8Call
    "groups": [],             # JS8Call groups to relay, e.g. ["@MYGROUP"]
    "default_to": "",         # where "HF: text" goes; blank = first group
    "js8call_prefix": "HF",
    "fldigi_prefix": "FL",
    "mesh_channel": 0,        # Meshtastic channel to use, in both directions
    "meshcore_channel": 1,    # same for MeshCore, where 0 is the public channel
    "retries": 2,             # automatic resends when no confirmation arrives
    "retry_minutes": 10,      # how long to wait for a confirmation
    "band_mode": "manual",    # manual (leave JS8Call alone), day, night or auto
    "antenna_by_hand": True,  # hold HF after a band change until someone confirms
    "antenna_band": "",       # the band the antenna was last confirmed for
    "day_khz": 7078,
    "night_khz": 3578,
    "day_start": "14:00",     # UTC, so both gateways change together
    "day_end": "21:00",
    "hf_per_hour": 12,        # limit on automatic HF transmissions
}
KEEP_MESSAGES = 5000

# Outgoing: queued -> sending -> sent                (can't be confirmed)
#                              -> waiting -> confirmed
#                                         -> unconfirmed  (ready to replay)
# Incoming: relayed | not relayed
SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    created REAL NOT NULL,
    direction TEXT NOT NULL,
    link TEXT NOT NULL,
    sender TEXT NOT NULL DEFAULT '',
    dest TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    automatic INTEGER NOT NULL DEFAULT 0,
    tries INTEGER NOT NULL DEFAULT 0,
    queued_at REAL,
    deadline REAL
);
CREATE INDEX IF NOT EXISTS by_status ON messages (status, link);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Store:
    def __init__(self, path):
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._db.executescript(SCHEMA)
        # We can't know whether a message cut off mid-send went out, so leave the
        # decision to resend it to the operator.
        self._run(
            "UPDATE messages SET status='unconfirmed', detail='Interrupted by a restart' "
            "WHERE status='sending'"
        )

    def _run(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args)

    def _all(self, sql, args=()):
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    # -- settings -----------------------------------------------------------
    def settings(self):
        saved = {r["key"]: json.loads(r["value"]) for r in self._all("SELECT * FROM settings")}
        return {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}

    def save_settings(self, changes):
        with self._lock:
            for key, value in changes.items():
                self._run("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(value)))

    # -- messages -----------------------------------------------------------
    def add_incoming(self, link, sender, dest, text, status, detail=""):
        return self._add("in", link, sender, dest, text, status, detail=detail)

    def add_outgoing(self, link, dest, text, sender="", automatic=False):
        return self._add("out", link, sender, dest, text, "queued", automatic=automatic)

    def _add(self, direction, link, sender, dest, text, status, detail="", automatic=False):
        now = time.time()
        with self._lock:
            row = self._run(
                "INSERT INTO messages (created, direction, link, sender, dest, text, status, "
                "detail, automatic, queued_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (now, direction, link, sender, dest, text, status, detail, int(automatic), now),
            )
            self._run(
                "DELETE FROM messages WHERE id <= ? AND status NOT IN "
                "('queued', 'sending', 'waiting')", (row.lastrowid - KEEP_MESSAGES,)
            )
            return row.lastrowid

    def update(self, message_id, **fields):
        names = ", ".join(f"{k}=?" for k in fields)
        self._run(f"UPDATE messages SET {names} WHERE id=?", (*fields.values(), message_id))

    def get(self, message_id):
        rows = self._all("SELECT * FROM messages WHERE id=?", (message_id,))
        return rows[0] if rows else None

    def recent(self, limit=200):
        return self._all("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,))

    def next_queued(self, links):
        """Queued messages, oldest first, skipping stations we already await a reply from.

        JS8Call acknowledgements don't say which message they are for, so only one
        message per station may be outstanding.
        """
        marks = ",".join("?" * len(links))
        return self._all(
            f"SELECT * FROM messages m WHERE status='queued' AND link IN ({marks}) AND NOT "
            "(link='js8call' AND EXISTS (SELECT 1 FROM messages w WHERE w.status='waiting' "
            "AND w.link='js8call' AND w.dest=m.dest)) ORDER BY queued_at, id", tuple(links),
        )

    def claim(self, message_id):
        """Mark a queued message as sending; False if it changed meanwhile."""
        return self._run(
            "UPDATE messages SET status='sending', detail='', tries=tries+1, deadline=? "
            "WHERE id=? AND status='queued'", (time.time(), message_id)
        ).rowcount == 1

    def expire_queued(self, before):
        self._run(
            "UPDATE messages SET status='unconfirmed', detail='Waited too long to be sent' "
            "WHERE status='queued' AND queued_at < ?", (before,)
        )

    def overdue(self, now):
        return self._all("SELECT * FROM messages WHERE status='waiting' AND deadline < ?", (now,))

    def confirm(self, message_id, detail):
        self._run(
            "UPDATE messages SET status='confirmed', detail=? WHERE id=? AND status IN "
            "('sending', 'waiting', 'queued', 'unconfirmed')", (detail, message_id)
        )

    def awaiting_station(self, callsign, since):
        """The message an acknowledgement from this station most likely refers to."""
        rows = self._all(
            "SELECT * FROM messages WHERE link='js8call' AND direction='out' AND dest=? "
            "AND tries > 0 AND deadline > ? "
            "AND status IN ('sending', 'waiting', 'queued', 'unconfirmed') "
            "ORDER BY status IN ('sending', 'waiting') DESC, deadline DESC LIMIT 1", (callsign, since),
        )
        return rows[0] if rows else None

    def finish_sending(self, message_id, status, deadline):
        """Move on from 'sending', unless the confirmation has already arrived."""
        self._run(
            "UPDATE messages SET status=?, deadline=? WHERE id=? AND status='sending'",
            (status, deadline, message_id),
        )

    def give_up(self, message_id, detail):
        self._run(
            "UPDATE messages SET status='unconfirmed', detail=? WHERE id=? AND status='waiting'",
            (detail, message_id),
        )

    def requeue(self, message_id, manual):
        """Queue a message again. A manual replay starts the retry count over."""
        reset = ", tries=0, automatic=0" if manual else ""
        allowed = "'unconfirmed', 'sent', 'confirmed'" if manual else "'waiting'"
        return self._run(
            f"UPDATE messages SET status='queued', detail='', queued_at=?{reset} "
            f"WHERE id=? AND direction='out' AND status IN ({allowed})", (time.time(), message_id)
        ).rowcount == 1

    def cancel(self, message_id):
        return self._run(
            "UPDATE messages SET status='unconfirmed', detail='Cancelled' "
            "WHERE id=? AND status IN ('queued', 'waiting')", (message_id,)
        ).rowcount == 1
