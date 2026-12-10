"""Historique SQLite : vehicles, sessions, dtc_events, freeze_frames, clear_events."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS vehicles (
    id          INTEGER PRIMARY KEY,
    profile_id  TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    vin         TEXT,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY,
    vehicle_id  INTEGER NOT NULL REFERENCES vehicles(id),
    started_at  TEXT NOT NULL,
    command     TEXT NOT NULL,
    source      TEXT NOT NULL,
    vin         TEXT
);
CREATE TABLE IF NOT EXISTS dtc_events (
    id          INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(id),
    kind        TEXT NOT NULL CHECK (kind IN ('stored', 'pending', 'permanent')),
    code        TEXT NOT NULL,
    label       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS freeze_frames (
    id          INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(id),
    dtc_code    TEXT,
    frame_no    INTEGER NOT NULL DEFAULT 0,
    data        TEXT NOT NULL            -- JSON {PID: valeur formatée}
);
CREATE TABLE IF NOT EXISTS clear_events (
    id              INTEGER PRIMARY KEY,
    session_id      INTEGER NOT NULL REFERENCES sessions(id),
    cleared_at      TEXT NOT NULL,
    success         INTEGER NOT NULL,    -- 1 = plus aucun code stocké / en attente après relecture
    codes_before    TEXT NOT NULL,       -- JSON [codes]
    remaining_after TEXT NOT NULL,       -- JSON [codes] stockés/en attente restants
    permanent_after TEXT NOT NULL,       -- JSON [codes] permanents (non effaçables)
    note            TEXT
);
-- module constructeur (expérimental)
CREATE TABLE IF NOT EXISTS ecu_backups (
    id          INTEGER PRIMARY KEY,
    recipe_id   TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('param', 'dtc')),
    did         TEXT,                    -- param : identifiant (hex)
    value_hex   TEXT,                    -- param : valeur sauvegardée (hex)
    dtc_json    TEXT,                    -- dtc : [{"dtc": hex, "status": n}]
    file_path   TEXT NOT NULL,
    restored_at TEXT
);
CREATE TABLE IF NOT EXISTS ecu_runs (
    id          INTEGER PRIMARY KEY,
    recipe_id   TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    mode        TEXT NOT NULL CHECK (mode IN ('dryrun', 'real')),
    action      TEXT NOT NULL,           -- read | write | restore | clear
    ok          INTEGER NOT NULL,
    summary     TEXT NOT NULL
);
"""


SCHEMA_VERSION = 3


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class SessionRecord:
    id: int
    started_at: str
    command: str
    source: str
    vin: str | None
    dtcs: list[tuple[str, str, str]] = field(default_factory=list)  # (kind, code, label)
    freeze_frames: list[tuple[str | None, dict]] = field(default_factory=list)
    clear: dict | None = None


class Database:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """Met à niveau une base créée par une version antérieure.

        v1 -> v2 : vehicles.vin (les bases v1 n'avaient pas cette colonne).
        Les tables étant créées par SCHEMA (IF NOT EXISTS), seules les colonnes
        ajoutées après coup sont à traiter ici.
        """
        columns = {r["name"] for r in self._conn.execute("PRAGMA table_info(vehicles)")}
        if "vin" not in columns:
            self._conn.execute("ALTER TABLE vehicles ADD COLUMN vin TEXT")
        self._conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # -- écriture ----------------------------------------------------------

    def get_or_create_vehicle(self, profile_id: str, name: str) -> int:
        row = self._conn.execute(
            "SELECT id FROM vehicles WHERE profile_id = ?", (profile_id,)
        ).fetchone()
        if row:
            return row["id"]
        cur = self._conn.execute(
            "INSERT INTO vehicles (profile_id, name, created_at) VALUES (?, ?, ?)",
            (profile_id, name, now_iso()),
        )
        self._conn.commit()
        return cur.lastrowid

    def save_vehicle(self, profile_id: str, name: str, vin: str | None = None) -> int:
        """Crée le véhicule s'il n'existe pas ; met à jour son VIN si `vin` est fourni."""
        vehicle_id = self.get_or_create_vehicle(profile_id, name)
        if vin:
            self.set_vehicle_vin(vehicle_id, vin)
        return vehicle_id

    def start_session(
        self, vehicle_id: int, command: str, source: str, vin: str | None
    ) -> int:
        cur = self._conn.execute(
            "INSERT INTO sessions (vehicle_id, started_at, command, source, vin) "
            "VALUES (?, ?, ?, ?, ?)",
            (vehicle_id, now_iso(), command, source, vin),
        )
        self._conn.commit()
        return cur.lastrowid

    def set_vehicle_vin(self, vehicle_id: int, vin: str) -> None:
        self._conn.execute("UPDATE vehicles SET vin = ? WHERE id = ?", (vin, vehicle_id))
        self._conn.commit()

    def save_dtcs(self, session_id: int, entries: Iterable[tuple[str, str, str]]) -> None:
        """entries : (kind, code, label)."""
        self._conn.executemany(
            "INSERT INTO dtc_events (session_id, kind, code, label) VALUES (?, ?, ?, ?)",
            [(session_id, k, c, l) for k, c, l in entries],
        )
        self._conn.commit()

    def save_freeze_frame(
        self, session_id: int, dtc_code: str | None, values: dict[str, str], frame_no: int = 0
    ) -> None:
        self._conn.execute(
            "INSERT INTO freeze_frames (session_id, dtc_code, frame_no, data) VALUES (?, ?, ?, ?)",
            (session_id, dtc_code, frame_no, json.dumps(values, ensure_ascii=False)),
        )
        self._conn.commit()

    def save_clear_event(
        self,
        session_id: int,
        success: bool,
        codes_before: list[str],
        remaining_after: list[str],
        permanent_after: list[str],
        note: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO clear_events (session_id, cleared_at, success, codes_before, "
            "remaining_after, permanent_after, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                session_id,
                now_iso(),
                int(success),
                json.dumps(codes_before),
                json.dumps(remaining_after),
                json.dumps(permanent_after),
                note,
            ),
        )
        self._conn.commit()

    # -- lecture -----------------------------------------------------------

    def find_vehicle(self, profile_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM vehicles WHERE profile_id = ?", (profile_id,)
        ).fetchone()

    def list_vehicles(self) -> list[sqlite3.Row]:
        return self._conn.execute("SELECT * FROM vehicles ORDER BY name").fetchall()

    def history(self, vehicle_id: int) -> list[SessionRecord]:
        """Sessions du véhicule, de la plus ancienne à la plus récente."""
        sessions = self._conn.execute(
            "SELECT * FROM sessions WHERE vehicle_id = ? ORDER BY id", (vehicle_id,)
        ).fetchall()
        records: list[SessionRecord] = []
        for s in sessions:
            rec = SessionRecord(s["id"], s["started_at"], s["command"], s["source"], s["vin"])
            rec.dtcs = [
                (r["kind"], r["code"], r["label"])
                for r in self._conn.execute(
                    "SELECT kind, code, label FROM dtc_events WHERE session_id = ? ORDER BY id",
                    (s["id"],),
                )
            ]
            rec.freeze_frames = [
                (r["dtc_code"], json.loads(r["data"]))
                for r in self._conn.execute(
                    "SELECT dtc_code, data FROM freeze_frames WHERE session_id = ? ORDER BY id",
                    (s["id"],),
                )
            ]
            clear = self._conn.execute(
                "SELECT * FROM clear_events WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (s["id"],),
            ).fetchone()
            if clear:
                rec.clear = {
                    "cleared_at": clear["cleared_at"],
                    "success": bool(clear["success"]),
                    "codes_before": json.loads(clear["codes_before"]),
                    "remaining_after": json.loads(clear["remaining_after"]),
                    "permanent_after": json.loads(clear["permanent_after"]),
                    "note": clear["note"],
                }
            records.append(rec)
        return records

    # -- module constructeur ---------------------------------------------------

    def save_ecu_backup(self, recipe_id: str, kind: str, file_path: str, did: str | None = None,
                        value_hex: str | None = None, dtc_json: str | None = None) -> int:
        cur = self._conn.execute(
            "INSERT INTO ecu_backups (recipe_id, created_at, kind, did, value_hex, dtc_json, file_path) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (recipe_id, now_iso(), kind, did, value_hex, dtc_json, file_path),
        )
        self._conn.commit()
        return cur.lastrowid

    def latest_ecu_backup(self, recipe_id: str, kind: str = "param") -> sqlite3.Row | None:
        """Dernière sauvegarde non encore restaurée."""
        return self._conn.execute(
            "SELECT * FROM ecu_backups WHERE recipe_id = ? AND kind = ? AND restored_at IS NULL "
            "ORDER BY id DESC LIMIT 1",
            (recipe_id, kind),
        ).fetchone()

    def list_ecu_backups(self, recipe_id: str) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM ecu_backups WHERE recipe_id = ? ORDER BY id", (recipe_id,)
        ).fetchall()

    def mark_ecu_backup_restored(self, backup_id: int) -> None:
        self._conn.execute("UPDATE ecu_backups SET restored_at = ? WHERE id = ?", (now_iso(), backup_id))
        self._conn.commit()

    def record_ecu_run(self, recipe_id: str, mode: str, action: str, ok: bool, summary: str) -> int:
        cur = self._conn.execute(
            "INSERT INTO ecu_runs (recipe_id, started_at, mode, action, ok, summary) VALUES (?, ?, ?, ?, ?, ?)",
            (recipe_id, now_iso(), mode, action, int(ok), summary),
        )
        self._conn.commit()
        return cur.lastrowid

    def list_ecu_runs(self, recipe_id: str) -> list[sqlite3.Row]:
        return self._conn.execute(
            "SELECT * FROM ecu_runs WHERE recipe_id = ? ORDER BY id", (recipe_id,)
        ).fetchall()

    def has_successful_dry_run(self, recipe_id: str, action: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM ecu_runs WHERE recipe_id = ? AND action = ? AND mode = 'dryrun' AND ok = 1 LIMIT 1",
            (recipe_id, action),
        ).fetchone()
        return row is not None
