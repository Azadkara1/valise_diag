import sqlite3

from valise.db import Database


def test_schema_has_the_five_tables(tmp_path):
    path = tmp_path / "t.db"
    Database(path).close()
    names = {r[0] for r in sqlite3.connect(path).execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"vehicles", "sessions", "dtc_events", "freeze_frames", "clear_events"} <= names


def test_old_database_is_migrated_with_vin_column(tmp_path):
    # Base « v1 » : table vehicles SANS colonne vin, avec des données à conserver.
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(
        """
        CREATE TABLE vehicles (id INTEGER PRIMARY KEY, profile_id TEXT NOT NULL UNIQUE,
                               name TEXT NOT NULL, created_at TEXT NOT NULL);
        INSERT INTO vehicles (profile_id, name, created_at) VALUES ('clio3', 'Clio', '2026-01-01');
        """
    )
    old.commit()
    old.close()

    with Database(path) as db:
        row = db.find_vehicle("clio3")
        assert row["name"] == "Clio" and row["vin"] is None  # données conservées
        db.save_vehicle("clio3", "Clio", "VF1BR0C0BB6543210")
        assert db.find_vehicle("clio3")["vin"] == "VF1BR0C0BB6543210"

    with Database(path) as db:  # rouverte : migration idempotente
        assert db.find_vehicle("clio3")["vin"] == "VF1BR0C0BB6543210"
    check = sqlite3.connect(path)
    assert check.execute("PRAGMA user_version").fetchone()[0] == 3
    assert {r[1] for r in check.execute("PRAGMA table_info(vehicles)")} >= {"vin"}


def test_save_vehicle_keeps_vin_when_none_given():
    with Database(":memory:") as db:
        vid = db.save_vehicle("q3_2021", "Q3", "VIN12345678901234")
        assert db.save_vehicle("q3_2021", "Q3") == vid
        assert db.find_vehicle("q3_2021")["vin"] == "VIN12345678901234"


def test_history_roundtrip():
    with Database(":memory:") as db:
        vid = db.get_or_create_vehicle("clio3", "Renault Clio 3")
        assert db.get_or_create_vehicle("clio3", "autre nom") == vid  # un seul véhicule par profil
        sid = db.start_session(vid, "clear", "sim:P0420", "VIN123")
        db.save_dtcs(sid, [("stored", "P0420", "Rendement du catalyseur")])
        db.save_freeze_frame(sid, "P0420", {"RPM": "2105 rpm"})
        db.save_clear_event(sid, True, ["P0420"], [], [])
        (rec,) = db.history(vid)
        assert rec.command == "clear" and rec.vin == "VIN123"
        assert rec.dtcs == [("stored", "P0420", "Rendement du catalyseur")]
        assert rec.freeze_frames == [("P0420", {"RPM": "2105 rpm"})]
        assert rec.clear["success"] and rec.clear["codes_before"] == ["P0420"]


def test_vehicles_are_separate():
    with Database(":memory:") as db:
        a = db.get_or_create_vehicle("clio3", "Clio")
        b = db.get_or_create_vehicle("q3_2021", "Q3")
        db.start_session(a, "scan", "sim:x", None)
        assert len(db.history(a)) == 1 and db.history(b) == []
