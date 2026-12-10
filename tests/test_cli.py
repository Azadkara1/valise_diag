"""Tests de bout en bout de la CLI, en simulation (aucun dongle)."""

import pytest

from valise import ports
from valise.cli import EXIT_FAIL, EXIT_NO_ADAPTER, EXIT_OK, main
from valise.db import Database


@pytest.fixture
def run(data_dir, capsys):
    def _run(*args):
        code = main(["--data-dir", str(data_dir), *args])
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    return _run


def answer(monkeypatch, *lines):
    it = iter(lines)
    monkeypatch.setattr("builtins.input", lambda *a: next(it))


def test_scan_shows_code_french_label_and_freeze_frame(run):
    code, out, _ = run("--profile", "clio3", "--sim", "P0420", "scan")
    assert code == EXIT_OK
    assert "P0420" in out
    assert "Rendement du catalyseur inférieur au seuil" in out
    assert "Freeze frame" in out and "Régime moteur" in out and "2105 rpm" in out


def test_scan_no_fault(run):
    code, out, _ = run("--profile", "clio3", "--sim", "aucun défaut", "scan")
    assert code == EXIT_OK and "Aucun code défaut" in out


def test_scan_two_codes_only_one_has_freeze_frame(run):
    _, out, _ = run("--profile", "q3_2021", "--sim", "P0171 + P0300", "scan")
    assert "Mélange trop pauvre" in out and "Ratés d'allumage" in out
    assert "déclenchée par P0300" in out


def test_manufacturer_code_in_scan(run):
    _, out, _ = run("--profile", "a3_2014", "--sim", "P1234", "scan")
    assert "code constructeur Audi, libellé inconnu" in out


def test_peugeot_profile_scan(run):
    _, out, _ = run("--profile", "peugeot", "--sim", "P0420 + P1435", "scan")
    assert "Peugeot" in out  # en-tête du profil
    assert "catalyseur" in out  # code générique : libellé FR
    # code constructeur : la marque est nommée, aucun libellé inventé
    assert "code constructeur Peugeot, libellé inconnu" in out


def test_full_clear_workflow(run, monkeypatch, data_dir):
    # 1) effacement avec confirmation
    answer(monkeypatch, "EFFACER")
    code, out, _ = run("--profile", "clio3", "--sim", "P0420", "clear")
    assert code == EXIT_OK
    assert "readiness monitors" in out and "50-100 km" in out and "permanents" in out
    assert "sauvegardés" in out and "Codes effacés" in out

    # 2) la sauvegarde avant effacement est bien en base
    with Database(data_dir / "valise_sim.db") as db:
        vehicle = db.find_vehicle("clio3")
        (session,) = db.history(vehicle["id"])
        assert session.command == "clear"
        assert [(k, c) for k, c, _ in session.dtcs] == [("stored", "P0420")]
        assert session.freeze_frames[0][0] == "P0420"
        assert session.clear["success"] and session.clear["codes_before"] == ["P0420"]

    # 3) un scan suivant (autre « processus ») ne montre plus rien
    code, out, _ = run("--profile", "clio3", "--sim", "P0420", "scan")
    assert "Rendement du catalyseur" not in out and "Aucun code défaut" in out

    # 4) l'historique montre les deux sessions
    code, out, _ = run("--profile", "clio3", "--sim", "P0420", "history")
    assert code == EXIT_OK
    assert "clear" in out and "scan" in out and "EFFACEMENT OK" in out

    # 5) --sim-reset restaure le scénario
    _, out, _ = run("--profile", "clio3", "--sim", "P0420", "--sim-reset", "scan")
    assert "P0420" in out


@pytest.mark.parametrize("typed", ["effacer", "oui", "", "EFFACERX"])
def test_clear_requires_exact_word(run, monkeypatch, data_dir, typed):
    answer(monkeypatch, typed)
    code, out, _ = run("--profile", "clio3", "--sim", "P0420", "clear")
    assert code == EXIT_FAIL and "annulé" in out

    _, out, _ = run("--profile", "clio3", "--sim", "P0420", "scan")
    assert "P0420" in out  # rien n'a été effacé
    with Database(data_dir / "valise_sim.db") as db:
        # seule la session du scan ci-dessus existe : l'annulation n'a rien enregistré
        assert [r.command for r in db.history(db.find_vehicle("clio3")["id"])] == ["scan"]


def test_clear_eof_cancels(run, monkeypatch):
    def eof(*a):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    code, out, _ = run("--profile", "clio3", "--sim", "P0420", "clear")
    assert code == EXIT_FAIL and "annulé" in out


def test_clear_with_nothing_to_clear(run):
    code, out, _ = run("--profile", "clio3", "--sim", "aucun défaut", "clear")
    assert code == EXIT_OK and "rien à effacer" in out


def test_history_is_per_vehicle(run):
    run("--profile", "clio3", "--sim", "P0420", "scan")
    run("--profile", "q3_2021", "--sim", "P0171", "scan")
    _, out, _ = run("--profile", "clio3", "--sim", "P0420", "history")
    assert "P0420" in out and "P0171" not in out
    _, out, _ = run("--sim", "P0420", "history")  # sans --profile : tous les véhicules
    assert "P0420" in out and "P0171" in out


def test_history_empty(run):
    _, out, _ = run("--profile", "clio3", "--sim", "P0420", "history")
    assert "Aucune session" in out


def test_freeze_command(run):
    _, out, _ = run("--profile", "clio3", "--sim", "P0420", "freeze")
    assert "Freeze frame" in out and "2105 rpm" in out


def test_live_command(run):
    code, out, _ = run("--profile", "clio3", "--sim", "P0420", "live", "--count", "2", "--interval", "0")
    assert code == EXIT_OK and "Régime moteur" in out


def test_no_adapter_gives_clear_message_without_traceback(run, monkeypatch):
    monkeypatch.setattr(ports.list_ports, "comports", lambda: [])
    code, out, err = run("--profile", "clio3", "scan")
    assert code == EXIT_NO_ADAPTER
    assert "aucun adaptateur détecté" in err
    assert "Traceback" not in out + err


def _fake_port(device, description, vid=None, pid=None):
    from types import SimpleNamespace

    return SimpleNamespace(device=device, description=description, vid=vid, pid=pid)


def test_ports_lists_the_detected_adapter(run, monkeypatch):
    monkeypatch.setattr(ports.list_ports, "comports", lambda: [
        _fake_port("COM3", "Bluetooth"),
        _fake_port("COM7", "USB-SERIAL CH340", 0x1A86, 0x7523),
    ])
    code, out, _ = run("ports")  # ni --profile ni --sim
    assert code == EXIT_OK
    assert "COM7" in out and "1A86:7523" in out and "CH340" in out
    assert "COM3" in out and "non reconnu" in out
    assert "Ouvert automatiquement" in out


def test_ports_without_ch340_suggests_port_option(run, monkeypatch):
    monkeypatch.setattr(ports.list_ports, "comports",
                        lambda: [_fake_port("COM3", "Bluetooth")])
    code, out, _ = run("ports")
    assert code == EXIT_NO_ADAPTER
    assert "--port COM3" in out


def test_ports_without_any_port_explains_wiring(run, monkeypatch):
    monkeypatch.setattr(ports.list_ports, "comports", lambda: [])
    code, out, _ = run("ports")
    assert code == EXIT_NO_ADAPTER
    assert "Aucun port série" in out and "CH340" in out


def test_unknown_profile_and_missing_profile(run):
    code, _, err = run("--profile", "zzz", "--sim", "P0420", "scan")
    assert code == EXIT_FAIL and "Profil inconnu" in err and "Traceback" not in err
    code, out, err = run("--sim", "P0420", "scan")
    assert code != EXIT_OK and "--profile" in out + err


def test_menu_scan_then_quit(run, monkeypatch):
    answer(monkeypatch, "1", "0")
    code, out, _ = run("--profile", "clio3", "--sim", "P0420")
    assert code == EXIT_OK and "P0420" in out


def test_menu_choose_profile_and_source(run, monkeypatch):
    # profil n°1, source simulation, scénario n°2 (P0420), scan, quitter
    answer(monkeypatch, "1", "2", "2", "1", "0")
    code, out, _ = run()
    assert code == EXIT_OK and "P0420" in out
