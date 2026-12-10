"""Tests de l'interface PySide6 : démarrage et parcours complet, hors écran, en simulation."""

import json
import sqlite3
import sys
import time

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from valise import vin as vinlib  # noqa: E402
from valise.connection import BackendError, SimBackend  # noqa: E402
from valise.gui import app as gui_app  # noqa: E402
from valise.gui.pages import defauts as defauts_module  # noqa: E402
from valise.gui.pages.defauts import ClearDialog  # noqa: E402

VIN_TYPED = "vf1br0c0bb6543210"  # saisi en minuscules : doit être mis en majuscules
VIN_NORMALIZED = "VF1BR0C0BB6543210"


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


def wait_until(qapp, condition, timeout=6.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return bool(condition())


class Harness:
    def __init__(self, qapp, data_dir):
        self.qapp, self.data_dir = qapp, data_dir
        self.windows = []
        self.messages: list[tuple[str, str]] = []
        self.uncaught: list = []

    def open(self, *argv, recipes_dir=None):
        args = gui_app.build_parser().parse_args([*argv, "--data-dir", str(self.data_dir)])
        _app, window = gui_app.create_window(args, recipes_dir)
        window.show()
        window.state.message.connect(lambda level, text: self.messages.append((level, text)))
        self.windows.append(window)
        return window

    def wait(self, condition, timeout=6.0):
        return wait_until(self.qapp, condition, timeout)

    def connected(self, window):
        assert self.wait(lambda: window.state.connected), "la simulation ne s'est pas connectée"

    def texts(self, level=None):
        return [t for lvl, t in self.messages if level is None or lvl == level]

    def db(self, name="valise_sim.db"):
        conn = sqlite3.connect(self.data_dir / name)
        conn.row_factory = sqlite3.Row
        return conn


@pytest.fixture
def gui(qapp, data_dir, monkeypatch):
    harness = Harness(qapp, data_dir)
    monkeypatch.setattr(sys, "excepthook", lambda *exc: harness.uncaught.append(exc))
    yield harness
    for window in harness.windows:
        window.close()
        window.deleteLater()
    qapp.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    # aucune exception non rattrapée dans un slot, aucune erreur interne affichée
    assert harness.uncaught == []
    assert not [t for t in harness.texts() if "interne" in t.lower() or "inattendue" in t.lower()]


def table_rows(table):
    return [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]


class FakeDialog:
    """Remplace ClearDialog : simule le choix de l'utilisateur sans fenêtre modale."""

    outcome = QDialog.Accepted
    seen_codes: list = []

    def __init__(self, codes, parent=None):
        FakeDialog.seen_codes = list(codes)

    def exec(self):
        return FakeDialog.outcome


# ---------------------------------------------------------------- démarrage


def test_starts_offscreen_and_connects_in_simulation(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)

    assert window.windowTitle() == "Valise OBD-II"
    assert list(window.pages) == ["Accueil", "Défauts", "Données live", "Historique", "Fonctions constructeur"]
    assert list(window.nav_buttons) == list(window.pages)
    assert window.banner.connection.text() == "Simulation : P0420"
    assert window.banner.vehicle.value.text() == "Renault Clio 3 (2011)"
    assert window.banner.vin.value.text() == "-"
    assert window.stack.currentIndex() == 0


def test_without_sim_nothing_is_connected_and_actions_are_disabled(gui):
    window = gui.open()
    gui.qapp.processEvents()
    assert not window.state.connected
    assert window.banner.connection.text() == "Non connecté"
    assert window.banner.vehicle.value.text() == "Aucun véhicule choisi"
    defauts = window.pages["Défauts"]
    assert not defauts.read_button.isEnabled() and not defauts.clear_button.isEnabled()
    assert not window.pages["Accueil"].read_button.isEnabled()
    assert not window.pages["Données live"].start_button.isEnabled()


def test_unknown_profile_is_a_clean_error(capsys):
    assert gui_app.main(["--profile", "zzz"]) == 2
    err = capsys.readouterr().err
    assert "Profil inconnu" in err and "Traceback" not in err


def test_navigation_buttons_switch_pages(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    for index, label in enumerate(window.pages):
        window.nav_buttons[label].click()
        assert window.stack.currentIndex() == index


# ---------------------------------------------------------------- VIN


def test_vin_field_uppercases_limits_and_filters(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    accueil = window.pages["Accueil"]
    QTest.keyClicks(accueil.vin_edit, VIN_TYPED)
    assert accueil.vin_edit.text() == VIN_NORMALIZED

    accueil.vin_edit.clear()
    QTest.keyClicks(accueil.vin_edit, "vf1ioq" + "a" * 30)
    text = accueil.vin_edit.text()
    assert len(text) == 17 and not set(text) & set("IOQ")
    assert not accueil.vin_hint.isHidden() and "I, O et Q" in accueil.vin_hint.text()


def test_vin_info_is_shown_and_informative(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    accueil = window.pages["Accueil"]
    QTest.keyClicks(accueil.vin_edit, VIN_TYPED)
    assert accueil.vin_format.text() == "Format correct."
    assert "Renault" in accueil.vin_maker.text()
    assert "indicatif" in accueil.vin_year.text() and "2011" in accueil.vin_year.text()
    assert "informatif" in accueil.vin_check.text()  # non bloquant


def test_short_vin_cannot_be_saved(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    accueil = window.pages["Accueil"]
    QTest.keyClicks(accueil.vin_edit, "VF1BR")
    assert "17 caractères" in accueil.vin_format.text()
    accueil.save_button.click()
    assert any("17 caractères" in t for t in gui.texts("error"))
    assert not (gui.data_dir / "valise_sim.db").exists() or gui.db().execute(
        "SELECT COUNT(*) FROM vehicles").fetchone()[0] == 0


def test_vehicle_is_saved_with_its_vin(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    accueil = window.pages["Accueil"]
    QTest.keyClicks(accueil.vin_edit, VIN_TYPED)
    accueil.save_button.click()
    row = gui.db().execute("SELECT * FROM vehicles WHERE profile_id = 'clio3'").fetchone()
    assert row["vin"] == VIN_NORMALIZED and row["name"] == "Renault Clio 3 (2011)"
    assert any("Véhicule enregistré" in t for t in gui.texts("ok"))
    assert window.banner.vin.value.text() == VIN_NORMALIZED


def test_saved_vin_is_reloaded_for_the_vehicle(gui, data_dir):
    first = gui.open("--sim", "P0420", "--profile", "clio3")
    QTest.keyClicks(first.pages["Accueil"].vin_edit, VIN_TYPED)
    first.pages["Accueil"].save_button.click()
    first.close()

    second = gui.open("--sim", "P0420", "--profile", "clio3")
    assert second.state.entered_vin == VIN_NORMALIZED
    assert second.pages["Accueil"].vin_edit.text() == VIN_NORMALIZED


def test_read_vin_from_car_fills_empty_field(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    accueil = window.pages["Accueil"]
    accueil.read_button.click()
    assert gui.wait(lambda: accueil.vin_edit.text() != "")
    assert vinlib.is_valid_format(accueil.vin_edit.text())
    assert window.state.read_vin == accueil.vin_edit.text()
    assert accueil.mismatch_card.isHidden()


def test_vin_mismatch_warns_clearly(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    accueil = window.pages["Accueil"]
    QTest.keyClicks(accueil.vin_edit, VIN_TYPED)
    accueil.read_button.click()
    assert gui.wait(lambda: window.state.read_vin is not None)

    assert window.state.vin_mismatch
    assert not accueil.mismatch_card.isHidden()
    assert VIN_NORMALIZED in accueil.mismatch_text.text() and window.state.read_vin in accueil.mismatch_text.text()
    assert window.message_bar.level == "warn" and not window.message_bar.isHidden()
    warning = gui.texts("warn")[-1]
    assert "différent" in warning and window.state.read_vin in warning and VIN_NORMALIZED in warning
    assert accueil.vin_edit.text() == VIN_NORMALIZED  # la saisie n'est jamais écrasée


# ---------------------------------------------------------------- défauts


def read_p0420(gui, window):
    defauts = window.pages["Défauts"]
    window.show_page("Défauts")
    defauts.read_button.click()
    assert gui.wait(lambda: defauts.table.rowCount() == 1)
    return defauts


def test_read_defects_shows_french_label_and_freeze_frame(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    defauts = read_p0420(gui, window)

    assert table_rows(defauts.table) == [
        ["P0420", "Rendement du catalyseur inférieur au seuil (banque 1)", "Stocké"]]
    assert defauts.table.selectionModel().selectedRows()  # première ligne sélectionnée
    assert defauts.detail_code.text() == "P0420"
    assert "catalyseur" in defauts.detail_label.text()
    assert not defauts.freeze_table.isHidden()
    values = dict(table_rows(defauts.freeze_table))
    assert values["Régime moteur"] == "2105 rpm"
    assert values["État du circuit carburant"].startswith("Boucle fermée")  # en français
    assert "1 code défaut lu" in defauts.summary.text()
    assert defauts.clear_button.isEnabled()


def test_two_codes_only_triggering_one_has_freeze_frame(gui):
    window = gui.open("--sim", "P0171 + P0300", "--profile", "q3_2021")
    gui.connected(window)
    defauts = window.pages["Défauts"]
    window.show_page("Défauts")
    defauts.read_button.click()
    assert gui.wait(lambda: defauts.table.rowCount() == 2)
    assert [r[0] for r in table_rows(defauts.table)] == ["P0171", "P0300"]

    defauts.table.selectRow(0)  # P0171 : pas de freeze frame
    assert defauts.freeze_table.isHidden() and "Pas de freeze frame" in defauts.freeze_note.text()
    defauts.table.selectRow(1)  # P0300 : la freeze frame
    assert not defauts.freeze_table.isHidden() and defauts.freeze_table.rowCount() > 0


def test_manufacturer_code_label(gui):
    window = gui.open("--sim", "P1234", "--profile", "a3_2014")
    gui.connected(window)
    defauts = window.pages["Défauts"]
    window.show_page("Défauts")
    defauts.read_button.click()
    assert gui.wait(lambda: defauts.table.rowCount() == 1)
    assert table_rows(defauts.table)[0][1] == "code constructeur Audi, libellé inconnu"


def test_peugeot_profile_in_gui(gui):
    window = gui.open("--sim", "P1435", "--profile", "peugeot")
    gui.connected(window)
    defauts = window.pages["Défauts"]
    window.show_page("Défauts")
    defauts.read_button.click()
    assert gui.wait(lambda: defauts.table.rowCount() == 1)
    assert table_rows(defauts.table)[0][1] == "code constructeur Peugeot, libellé inconnu"


def test_no_fault_scenario(gui):
    window = gui.open("--sim", "aucun défaut", "--profile", "clio3")
    gui.connected(window)
    defauts = window.pages["Défauts"]
    window.show_page("Défauts")
    defauts.read_button.click()
    assert gui.wait(lambda: "Aucun code défaut" in defauts.summary.text())
    assert defauts.table.rowCount() == 0 and not defauts.clear_button.isEnabled()


def test_clear_dialog_requires_exact_word(gui):
    dialog = ClearDialog(["P0420"])
    gui.windows.append(dialog)
    texts = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "readiness monitors" in texts and "50-100 km" in texts and "permanents" in texts
    assert "P0420" in texts

    assert not dialog.confirm_button.isEnabled()
    for wrong in ("effacer", "EFFACE", "OUI", "EFFACERX", ""):
        dialog.edit.setText(wrong)
        assert not dialog.confirm_button.isEnabled(), wrong
    dialog.edit.setText("EFFACER")
    assert dialog.confirm_button.isEnabled()
    dialog.show()
    dialog.confirm_button.click()
    assert dialog.result() == QDialog.Accepted


def test_clear_dialog_cancel(gui):
    dialog = ClearDialog(["P0420"])
    gui.windows.append(dialog)
    dialog.show()
    dialog.cancel_button.click()
    assert dialog.result() == QDialog.Rejected


def test_cancelled_clear_changes_nothing(gui, monkeypatch):
    monkeypatch.setattr(defauts_module, "ClearDialog", FakeDialog)
    FakeDialog.outcome = QDialog.Rejected
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    defauts = read_p0420(gui, window)

    defauts.clear_button.click()
    assert FakeDialog.seen_codes == ["P0420"]
    gui.qapp.processEvents()
    assert defauts.table.rowCount() == 1
    assert any("annulé" in t for t in gui.texts("info"))
    commands = [r[0] for r in gui.db().execute("SELECT command FROM sessions ORDER BY id")]
    assert commands == ["scan"]  # aucune session « clear »


def test_full_workflow_vin_read_clear_reread_history(gui, monkeypatch):
    monkeypatch.setattr(defauts_module, "ClearDialog", FakeDialog)
    FakeDialog.outcome = QDialog.Accepted
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)

    # 1) VIN saisi puis véhicule enregistré
    accueil = window.pages["Accueil"]
    QTest.keyClicks(accueil.vin_edit, VIN_TYPED)
    accueil.save_button.click()

    # 2) lecture de P0420 avec libellé FR
    defauts = read_p0420(gui, window)
    assert "catalyseur" in table_rows(defauts.table)[0][1]

    # 3) effacement avec confirmation, puis relecture vide
    defauts.clear_button.click()
    assert gui.wait(lambda: defauts.table.rowCount() == 0 and "Aucun code défaut" in defauts.summary.text())
    assert any("Codes effacés" in t for t in gui.texts("ok"))
    assert not defauts.clear_button.isEnabled()

    # la sauvegarde préalable est bien en base (session « clear » avec le code et sa freeze frame)
    db = gui.db()
    clear_session = db.execute("SELECT id FROM sessions WHERE command = 'clear'").fetchone()["id"]
    assert [r["code"] for r in db.execute(
        "SELECT code FROM dtc_events WHERE session_id = ?", (clear_session,))] == ["P0420"]
    assert db.execute("SELECT dtc_code FROM freeze_frames WHERE session_id = ?",
                      (clear_session,)).fetchone()["dtc_code"] == "P0420"
    event = db.execute("SELECT * FROM clear_events WHERE session_id = ?", (clear_session,)).fetchone()
    assert event["success"] == 1 and json.loads(event["codes_before"]) == ["P0420"]
    assert db.execute("SELECT vin FROM vehicles").fetchone()["vin"] == VIN_NORMALIZED

    # 4) historique à jour : lecture, effacement, relecture (la plus récente d'abord)
    window.show_page("Historique")
    historique = window.pages["Historique"]
    assert gui.wait(lambda: historique.table.rowCount() == 3)
    rows = table_rows(historique.table)
    assert [r[2] for r in rows] == ["Lecture", "Effacement", "Lecture"]
    assert "P0420" in rows[1][3] and "effacement réussi" in rows[1][3]
    assert rows[0][3] == "Aucun code"
    historique.table.selectRow(1)
    detail = historique.detail.toPlainText()
    assert "P0420" in detail and "Freeze frame" in detail and "Effacement : réussi" in detail

    # 5) un nouveau lancement (autre « processus ») voit toujours la liste vide
    window.close()
    again = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(again)
    d2 = again.pages["Défauts"]
    again.show_page("Défauts")
    d2.read_button.click()
    assert gui.wait(lambda: "Aucun code défaut" in d2.summary.text())


def test_permanent_codes_survive_clear_message(gui, monkeypatch):
    monkeypatch.setattr(defauts_module, "ClearDialog", FakeDialog)
    FakeDialog.outcome = QDialog.Accepted
    original = SimBackend.__init__

    def with_permanent(self, scenario, **kw):
        original(self, scenario, permanent=["P0420"], **kw)

    monkeypatch.setattr(SimBackend, "__init__", with_permanent)
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    defauts = window.pages["Défauts"]
    window.show_page("Défauts")
    defauts.read_button.click()
    assert gui.wait(lambda: defauts.table.rowCount() == 2)  # stocké + permanent
    defauts.clear_button.click()
    assert gui.wait(lambda: any("permanents" in t for t in gui.texts("ok")))
    assert gui.wait(lambda: defauts.table.rowCount() == 1)
    assert table_rows(defauts.table)[0][2] == "Permanent"


def test_backend_error_is_shown_in_banner_not_as_traceback(gui, monkeypatch):
    def boom(self):
        raise BackendError("le calculateur ne répond pas")

    monkeypatch.setattr(SimBackend, "read_dtcs", boom)
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    defauts = window.pages["Défauts"]
    window.show_page("Défauts")
    defauts.read_button.click()
    assert gui.wait(lambda: window.message_bar.level == "error")
    assert "le calculateur ne répond pas" in window.message_bar.text.text()
    assert "Traceback" not in window.message_bar.text.text()
    assert defauts.read_button.isEnabled()  # l'interface reste utilisable


def test_unexpected_exception_in_worker_is_readable(gui, monkeypatch):
    monkeypatch.setattr(SimBackend, "read_dtcs", lambda self: 1 / 0)
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    window.show_page("Défauts")
    window.pages["Défauts"].read_button.click()
    assert gui.wait(lambda: window.message_bar.level == "error")
    assert "Erreur inattendue" in window.message_bar.text.text()
    assert "Traceback" not in window.message_bar.text.text()
    gui.messages.clear()  # erreur provoquée volontairement : la fixture ne doit pas la compter


def test_connection_failure_message(gui):
    # Sans dongle ni port : message clair dans le bandeau, pas de traceback.
    from valise import ports

    window = gui.open("--profile", "clio3")
    original = ports.list_ports.comports
    ports.list_ports.comports = lambda: []
    try:
        window.pages["Accueil"].connect_button.click()
        assert gui.wait(lambda: window.message_bar.level == "error")
    finally:
        ports.list_ports.comports = original
    assert "aucun adaptateur détecté" in window.message_bar.text.text()
    assert window.banner.connection.text() == "Non connecté"
    assert not window.state.connecting


# ---------------------------------------------------------------- live


def test_live_cards_refresh_and_stop(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    live = window.pages["Données live"]
    window.show_page("Données live")
    assert live.start_button.isEnabled() and not live.stop_button.isEnabled()

    live.start_button.click()
    assert gui.wait(lambda: len(live._cards) == 6)
    assert live.timer.isActive() and live.timer.interval() == 1000
    assert gui.wait(lambda: live._cards["RPM"].value.text() != "-")
    assert live._cards["RPM"].unit.text() == "rpm"
    assert live._cards["COOLANT_TEMP"].unit.text() == "°C"
    assert not live.start_button.isEnabled() and live.stop_button.isEnabled()

    live.stop_button.click()
    assert not live.timer.isActive()
    assert live.start_button.isEnabled() and not live.stop_button.isEnabled()


def test_live_only_shows_supported_pids(gui, monkeypatch):
    monkeypatch.setattr(SimBackend, "supported_pids", lambda self, names: ["RPM", "SPEED"])
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    live = window.pages["Données live"]
    window.show_page("Données live")
    live.start_button.click()
    assert gui.wait(lambda: len(live._cards) == 2)
    assert set(live._cards) == {"RPM", "SPEED"}


def test_live_stops_when_leaving_page_or_disconnecting(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    live = window.pages["Données live"]
    window.show_page("Données live")
    live.start_button.click()
    assert gui.wait(lambda: live.timer.isActive())
    window.show_page("Défauts")
    assert not live.timer.isActive()

    window.show_page("Données live")
    live.start_button.click()
    assert gui.wait(lambda: live.timer.isActive())
    window.state.disconnect()
    assert gui.wait(lambda: not live.timer.isActive() and not live._cards)


# ---------------------------------------------------------------- constructeur (aperçu ; flux dans test_gui_ecu.py)


def test_manufacturer_page_without_recipes(gui, tmp_path):
    window = gui.open("--sim", "P0420", "--profile", "clio3", recipes_dir=tmp_path / "vide")
    page = window.pages["Fonctions constructeur"]
    assert not page.empty.isHidden() and page.empty.text() == "Aucune fonction chargée."
    assert page.unsupported.text() == "Non pris en charge : immobiliseur, kilométrage, clés, FAP/EGR, licences."
    assert page._cards == {}


def test_manufacturer_page_shows_the_shipped_templates_as_incomplete(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    page = window.pages["Fonctions constructeur"]
    assert page.empty.isHidden()
    assert set(page._cards) == {"clio3_bip_ceinture", "a3_reset_revision",
                                "dtc_calculateur_generique", "peugeot_dtc_calculateur"}
    for refs in page._cards.values():
        assert refs.state_badge.text() == "INCOMPLÈTE" and refs.status_badge.text() == "NON VÉRIFIÉ"
        assert refs.buttons == {}  # inutilisable : aucun bouton d'action


# ---------------------------------------------------------------- fermeture


def test_clean_shutdown_closes_the_connection(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    backend = window.state.backend
    closed = []
    original = backend.close
    backend.close = lambda: (closed.append(True), original())[1]
    window.close()
    assert closed and window.state.backend is None
    assert not window.state.executor.busy


def test_close_while_busy_waits_for_worker(gui):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    window.show_page("Défauts")
    window.pages["Défauts"].read_button.click()
    window.close()  # fermeture immédiate, lecture encore en cours : ne doit pas planter
    gui.qapp.processEvents()
    assert not window.state.executor.busy or gui.wait(lambda: not window.state.executor.busy)


def test_profile_change_in_simulation_reconnects_with_its_own_state(gui, monkeypatch):
    window = gui.open("--sim", "P0420", "--profile", "clio3")
    gui.connected(window)
    accueil = window.pages["Accueil"]
    index = accueil.profile.findData("q3_2021")
    accueil.profile.setCurrentIndex(index)
    accueil.profile.activated.emit(index)
    assert window.state.profile.id == "q3_2021"
    assert gui.wait(lambda: window.state.connected)
    assert window.banner.vehicle.value.text() == "Audi Q3 (2021)"
