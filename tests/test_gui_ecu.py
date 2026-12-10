"""Page « Fonctions constructeur » : cartes, dialogues, flux complets, journal (simulation, hors écran)."""

import json

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QDialog, QLabel  # noqa: E402

from ecu_support import DTC_BASE, recipe_dict, write_recipe  # noqa: E402
from test_gui import gui, qapp  # noqa: E402,F401  (fixtures)
from valise.ecu import recipe as R  # noqa: E402
from valise.ecu import safety  # noqa: E402
from valise.ecu.session import Checklist  # noqa: E402
from valise.gui.pages import constructeur as page_module  # noqa: E402
from valise.gui.pages.constructeur import (  # noqa: E402
    ChecklistDialog,
    ClearDtcDialog,
    ValidateDialog,
    WriteConfirmDialog,
)

PHRASE = "JE COMPRENDS"


# ---------------------------------------------------------------- faux dialogues


class Choices:
    """Réponses simulées de l'utilisateur aux dialogues (remises à zéro avant chaque test)."""

    checklist_ok = True
    confirm_ok = True
    phrase = PHRASE
    ack = True
    validate_ok = True
    note = "Vérifiée sur le véhicule"
    day = "2026-11-24"
    shown: list = []


class FakeChecklist:
    def __init__(self, parent=None):
        Choices.shown.append("checklist")

    def exec(self):
        return QDialog.Accepted if Choices.checklist_ok else QDialog.Rejected

    def checklist(self):
        return Checklist(True, True)


class FakeWriteConfirm:
    def __init__(self, recipe, plan, parent=None):
        Choices.shown.append(("write", plan.kind, plan.value_before, plan.value_new, plan.dry_run))

    def exec(self):
        return QDialog.Accepted if Choices.confirm_ok else QDialog.Rejected

    def phrase(self):
        return Choices.phrase


class FakeClear:
    def __init__(self, recipe, plan, parent=None):
        Choices.shown.append(("clear", [d.dtc_hex for d in plan.dtcs_before], plan.dry_run))

    def exec(self):
        return QDialog.Accepted if Choices.confirm_ok else QDialog.Rejected

    def phrase(self):
        return Choices.phrase

    def warning_acknowledged(self):
        return Choices.ack


class FakeValidate:
    def __init__(self, title, parent=None):
        Choices.shown.append(("validate", title))

    def exec(self):
        return QDialog.Accepted if Choices.validate_ok else QDialog.Rejected

    def values(self):
        return Choices.note, Choices.day


@pytest.fixture(autouse=True)
def fake_dialogs(monkeypatch):
    Choices.checklist_ok = Choices.confirm_ok = Choices.ack = Choices.validate_ok = True
    Choices.phrase, Choices.note, Choices.day, Choices.shown = PHRASE, "Vérifiée sur le véhicule", "2026-11-24", []
    monkeypatch.setattr(page_module, "ChecklistDialog", FakeChecklist)
    monkeypatch.setattr(page_module, "WriteConfirmDialog", FakeWriteConfirm)
    monkeypatch.setattr(page_module, "ClearDtcDialog", FakeClear)
    monkeypatch.setattr(page_module, "ValidateDialog", FakeValidate)


# ---------------------------------------------------------------- aides


@pytest.fixture
def recipes_dir(tmp_path):
    folder = tmp_path / "recettes"
    write_recipe(folder, recipe_dict())  # test_param (écriture), véhicule clio3
    write_recipe(folder, dict(DTC_BASE))  # test_dtc (effacement), véhicule clio3
    return folder


def open_page(gui, recipes_dir, *argv):
    window = gui.open("--sim", "P0420", "--profile", "clio3", *argv, recipes_dir=recipes_dir)
    gui.connected(window)
    window.show_page("Fonctions constructeur")
    return window, window.pages["Fonctions constructeur"]


def ecu_for(window, recipe_id):
    return next(e for key, e in window.state._sim_ecus.items() if key[0] == recipe_id)


def idle(gui, window):
    assert gui.wait(lambda: not window.state.busy)


def click(gui, window, button):
    button.click()
    gui.qapp.processEvents()
    idle(gui, window)
    gui.qapp.processEvents()


def dry_run_write(gui, window, page):
    click(gui, window, page._cards["test_param"].buttons["write"])


def real_write_setup(gui, window, page):
    dry_run_write(gui, window, page)  # essai à blanc préalable (obligatoire)
    page.dry_run.setChecked(False)


# ---------------------------------------------------------------- cartes


def test_cards_for_valid_incomplete_and_forbidden_recipes(gui, tmp_path):
    folder = tmp_path / "recettes"
    write_recipe(folder, recipe_dict())
    write_recipe(folder, recipe_dict(id="interdit", categorie="immobiliseur"))
    incomplete = recipe_dict(id="incomplet")
    incomplete["calculateur"]["adresse_requete"] = "A_RENSEIGNER"
    write_recipe(folder, incomplete)
    write_recipe(folder, recipe_dict(id="valide", statut="VALIDE", notes_validation="ok", date_validation="2026-01-02"))
    window, page = open_page(gui, folder)

    ok, forbidden, inc, valid = (page._cards[k] for k in ("test_param", "interdit", "incomplet", "valide"))
    assert ok.status_badge.text() == "NON VÉRIFIÉ" and ok.status_badge.level == "warn"
    assert set(ok.buttons) == {"read", "write", "restore", "validate"}
    assert valid.status_badge.text() == "VALIDÉ" and valid.status_badge.level == "ok"
    assert "unvalidate" in valid.buttons and "validate" not in valid.buttons

    assert forbidden.state_badge.text() == "REFUSÉE" and forbidden.state_badge.level == "error"
    assert forbidden.buttons == {} and forbidden.card.property("level") == "error"
    texts = " ".join(w.text() for w in forbidden.card.findChildren(QLabel))
    assert "interdite" in texts.lower() and "immobiliseur" in texts

    assert inc.state_badge.text() == "INCOMPLÈTE" and inc.buttons == {}
    assert "calculateur.adresse_requete" in " ".join(w.text() for w in inc.card.findChildren(QLabel))


def test_buttons_follow_the_selected_vehicle(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    refs = page._cards["test_param"]
    assert all(b.isEnabled() for b in refs.buttons.values()) and refs.hint.text() == ""

    accueil = window.pages["Accueil"]
    index = accueil.profile.findData("q3_2021")
    accueil.profile.setCurrentIndex(index)
    accueil.profile.activated.emit(index)
    idle(gui, window)
    for key in ("read", "write", "restore"):
        assert not refs.buttons[key].isEnabled()
    assert "clio3" in refs.hint.text() and "accueil" in refs.hint.text()
    assert refs.buttons["validate"].isEnabled()  # la validation ne dépend pas du véhicule

    accueil.profile.setCurrentIndex(-1)
    window.state.set_profile(None)
    idle(gui, window)
    assert not refs.buttons["read"].isEnabled()


def test_dry_run_is_checked_by_default(gui, recipes_dir):
    _window, page = open_page(gui, recipes_dir)
    assert page.dry_run.isChecked() and "aucune écriture" in page.dry_run.text()


# ---------------------------------------------------------------- lecture


def test_read_param_shows_value_and_frames(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    click(gui, window, page._cards["test_param"].buttons["read"])
    assert "Valeur lue (1234) : 00 (désactivé)" in page.result.toPlainText()
    journal = page.journal.toPlainText()
    assert "22 12 34" in journal and "62 12 34 00" in journal and "TX" in journal and "RX" in journal
    assert window.message_bar.level == "ok"


def test_read_dtcs(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    click(gui, window, page._cards["test_dtc"].buttons["read"])
    text = page.result.toPlainText()
    assert "2 défaut(s) lu(s)" in text and "000001" in text and "000002" in text


# ---------------------------------------------------------------- écriture


def test_dry_run_write_sends_nothing_and_unlocks_real_mode(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    dry_run_write(gui, window, page)
    ecu = ecu_for(window, "test_param")
    assert ecu.received_with(0x2E) == [] and ecu.params[bytes.fromhex("1234")] == b"\x00"
    assert "Essai à blanc terminé" in page.result.toPlainText() and "rien n'a été envoyé" in page.result.toPlainText()
    assert "NON ENVOYÉ" in page.journal.toPlainText() and "2E 12 34 01" in page.journal.toPlainText()
    assert Choices.shown[0] == "checklist"
    assert Choices.shown[1] == ("write", "write", b"\x00", b"\x01", True)  # avant / après affichés


def test_real_write_full_flow(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    real_write_setup(gui, window, page)
    Choices.shown.clear()
    click(gui, window, page._cards["test_param"].buttons["write"])

    ecu = ecu_for(window, "test_param")
    assert ecu.params[bytes.fromhex("1234")] == b"\x01"
    assert len(ecu.received_with(0x2E)) == 1
    assert Choices.shown == ["checklist", ("write", "write", b"\x00", b"\x01", False)]
    text = page.result.toPlainText()
    assert "Écriture vérifiée" in text and "00 (désactivé) -> 01 (activé)" in text and "Sauvegarde" in text
    files = list((gui.data_dir / "backups").glob("*_test_param.json"))
    assert len(files) == 1 and json.loads(files[0].read_text(encoding="utf-8"))["valeur"] == "00"
    row = gui.db().execute("SELECT * FROM ecu_backups").fetchone()
    assert row["value_hex"] == "00"
    assert R.load_recipe_file(window.pages["Fonctions constructeur"]._cards["test_param"].item.path
                              ).recipe.statut == "NON_VERIFIE"  # jamais validée automatiquement


def test_real_write_is_refused_without_prior_dry_run(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    page.dry_run.setChecked(False)
    click(gui, window, page._cards["test_param"].buttons["write"])
    assert window.message_bar.level == "error" and "Premier essai" in window.message_bar.text.text()
    assert "ÉCHEC" in page.result.toPlainText()
    assert ecu_for(window, "test_param").received_with(0x2E) == []
    assert "Traceback" not in window.message_bar.text.text()


def test_cancelled_checklist_sends_nothing_at_all(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    Choices.checklist_ok = False
    click(gui, window, page._cards["test_param"].buttons["write"])
    assert window.state._sim_ecus == {}  # aucune liaison n'a même été créée
    assert any("annulée" in t for t in gui.texts("info"))
    assert not (gui.data_dir / "backups").exists()


def test_cancelled_confirmation_writes_nothing(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    real_write_setup(gui, window, page)
    Choices.confirm_ok = False
    click(gui, window, page._cards["test_param"].buttons["write"])
    ecu = ecu_for(window, "test_param")
    assert ecu.params[bytes.fromhex("1234")] == b"\x00" and ecu.received_with(0x2E) == []
    assert "Annulé avant écriture" in page.result.toPlainText()


def test_wrong_phrase_is_refused_by_the_core_even_if_the_dialog_let_it_through(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    real_write_setup(gui, window, page)
    Choices.phrase = "oui"
    click(gui, window, page._cards["test_param"].buttons["write"])
    assert window.message_bar.level == "error" and "JE COMPRENDS" in window.message_bar.text.text()
    assert ecu_for(window, "test_param").received_with(0x2E) == []


def test_negative_response_stops_and_is_shown_in_clear_french(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    real_write_setup(gui, window, page)
    ecu_for(window, "test_param").fail_next(0x2E, 0x22)
    click(gui, window, page._cards["test_param"].buttons["write"])
    message = window.message_bar.text.text()
    assert window.message_bar.level == "error" and "conditions non remplies" in message and "NRC 0x22" in message
    assert "ÉCHEC" in page.result.toPlainText() and "Traceback" not in message
    assert ecu_for(window, "test_param").params[bytes.fromhex("1234")] == b"\x00"
    assert "ERR" in page.journal.toPlainText()
    assert 0x27 not in ecu_for(window, "test_param").received_sids()


def test_security_refusal_message(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    real_write_setup(gui, window, page)
    ecu_for(window, "test_param").fail_next(0x2E, 0x33)
    click(gui, window, page._cards["test_param"].buttons["write"])
    assert "accès sécurisé" in window.message_bar.text.text() and "contourné" in window.message_bar.text.text()


# ---------------------------------------------------------------- restauration


def test_restore_after_a_real_write(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    real_write_setup(gui, window, page)
    click(gui, window, page._cards["test_param"].buttons["write"])
    ecu = ecu_for(window, "test_param")
    assert ecu.params[bytes.fromhex("1234")] == b"\x01"

    Choices.shown.clear()
    click(gui, window, page._cards["test_param"].buttons["restore"])
    assert ecu.params[bytes.fromhex("1234")] == b"\x00"
    assert Choices.shown[1] == ("write", "restore", b"\x01", b"\x00", False)
    assert "Restauration vérifiée" in page.result.toPlainText()


def test_restore_without_backup_explains(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    click(gui, window, page._cards["test_param"].buttons["restore"])
    assert window.message_bar.level == "error" and "Aucune sauvegarde" in window.message_bar.text.text()


# ---------------------------------------------------------------- effacement de DTC


def test_clear_dtcs_flow(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    click(gui, window, page._cards["test_dtc"].buttons["clear"])  # essai à blanc
    ecu = ecu_for(window, "test_dtc")
    assert ecu.received_with(0x14) == [] and len(ecu.dtcs) == 2
    assert "n'a PAS été envoyé" in page.result.toPlainText()

    page.dry_run.setChecked(False)
    Choices.shown.clear()
    click(gui, window, page._cards["test_dtc"].buttons["clear"])
    assert ecu.dtcs == [] and len(ecu.received_with(0x14)) == 1
    assert Choices.shown[1] == ("clear", ["000001", "000002"], False)
    assert "Effacement envoyé. Défauts restants : 0" in page.result.toPlainText()
    assert list((gui.data_dir / "backups").glob("*_test_dtc.json"))  # sauvegarde préalable


def test_clear_dtcs_without_warning_acknowledgement_is_refused(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    click(gui, window, page._cards["test_dtc"].buttons["clear"])
    page.dry_run.setChecked(False)
    Choices.ack = False
    click(gui, window, page._cards["test_dtc"].buttons["clear"])
    assert "corrige la cause avant d'effacer" in window.message_bar.text.text()
    assert len(ecu_for(window, "test_dtc").dtcs) == 2


# ---------------------------------------------------------------- validation manuelle


def test_manual_validation_and_removal(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    refs = page._cards["test_param"]
    assert refs.status_badge.text() == "NON VÉRIFIÉ"

    click(gui, window, refs.buttons["validate"])
    refs = page._cards["test_param"]  # la carte a été reconstruite
    assert refs.status_badge.text() == "VALIDÉ" and refs.status_badge.level == "ok"
    raw = json.loads(refs.item.path.read_text(encoding="utf-8"))
    assert raw["statut"] == "VALIDE" and raw["notes_validation"] == "Vérifiée sur le véhicule"
    assert raw["date_validation"] == "2026-11-24"
    assert Choices.shown[-1] == ("validate", "Paramètre de test")

    click(gui, window, refs.buttons["unvalidate"])
    assert page._cards["test_param"].status_badge.text() == "NON VÉRIFIÉ"


def test_cancelled_validation_changes_nothing(gui, recipes_dir):
    window, page = open_page(gui, recipes_dir)
    Choices.validate_ok = False
    click(gui, window, page._cards["test_param"].buttons["validate"])
    assert json.loads(page._cards["test_param"].item.path.read_text(encoding="utf-8"))["statut"] == "NON_VERIFIE"


def test_validated_recipe_does_not_ask_for_the_phrase_but_core_agrees(gui, recipes_dir):
    R.mark_validated(recipes_dir / "test_param.json", "ok", "2026-11-24")
    window, page = open_page(gui, recipes_dir)
    Choices.phrase = None  # le dialogue ne demande rien pour une recette VALIDÉE
    real_write_setup(gui, window, page)
    click(gui, window, page._cards["test_param"].buttons["write"])
    assert ecu_for(window, "test_param").params[bytes.fromhex("1234")] == b"\x01"


# ---------------------------------------------------------------- journal


def test_journal_tab_export_and_clear_display(gui, recipes_dir, tmp_path):
    window, page = open_page(gui, recipes_dir)
    click(gui, window, page._cards["test_param"].buttons["read"])
    assert page.tabs.tabText(1) == "Journal" and "62 12 34 00" in page.journal.toPlainText()

    path = page.export_journal(tmp_path / "export" / "journal.txt")
    text = path.read_text(encoding="utf-8")
    assert "journal des trames" in text and "Liaison : simulation" in text and "test_param" in text
    assert "22 12 34" in text and "62 12 34 00" in text and text.count("[") >= 4

    page._on_clear_log()
    assert page.journal.toPlainText() == ""
    assert "62 12 34 00" in window.state.ecu_log.as_text()  # le journal en mémoire reste exportable


def test_real_link_without_adapter_gives_a_clear_message(gui, recipes_dir, monkeypatch):
    from valise import ports

    monkeypatch.setattr(ports.list_ports, "comports", lambda: [])
    window = gui.open("--profile", "clio3", recipes_dir=recipes_dir)  # pas de --sim : dongle réel
    window.show_page("Fonctions constructeur")
    page = window.pages["Fonctions constructeur"]
    assert "ELM327" in page.link_label.text()
    click(gui, window, page._cards["test_param"].buttons["read"])
    assert window.message_bar.level == "error"
    assert "aucun adaptateur détecté" in window.message_bar.text.text()
    assert "Traceback" not in window.message_bar.text.text()


# ---------------------------------------------------------------- vrais dialogues (sans les faux)


def test_checklist_dialog_needs_both_boxes(gui):
    dialog = ChecklistDialog()
    gui.windows.append(dialog)
    assert not dialog.confirm_button.isEnabled()
    keys = list(dialog.boxes)
    dialog.boxes[keys[0]].setChecked(True)
    assert not dialog.confirm_button.isEnabled()
    dialog.boxes[keys[1]].setChecked(True)
    assert dialog.confirm_button.isEnabled() and dialog.checklist().complete()
    texts = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "Une écriture interrompue" in texts
    assert [text for _k, text in safety.CHECKLIST_ITEMS] == [b.text() for b in dialog.boxes.values()]


def _plan(recipe, dry_run=False, kind="write"):
    from valise.ecu.session import WritePlan

    return WritePlan(recipe, kind, recipe.did, b"\x00", b"\x01", dry_run)


def test_write_confirm_dialog_phrase_gating_and_before_after(gui, tmp_path):
    recipe = R.load_recipe_file(write_recipe(tmp_path, recipe_dict())).recipe
    dialog = WriteConfirmDialog(recipe, _plan(recipe))
    gui.windows.append(dialog)
    assert "00 (désactivé)" in dialog.before_label.text() and "01 (activé)" in dialog.after_label.text()
    assert not dialog.confirm_button.isEnabled()
    for wrong in ("je comprends", "JE COMPRENDS PAS", ""):
        dialog.phrase_edit.setText(wrong)
        assert not dialog.confirm_button.isEnabled(), wrong
    dialog.phrase_edit.setText(PHRASE)
    assert dialog.confirm_button.isEnabled() and dialog.phrase() == PHRASE

    dry = WriteConfirmDialog(recipe, _plan(recipe, dry_run=True))
    gui.windows.append(dry)
    assert "essai à blanc" in dry.confirm_button.text().lower()
    assert any("NON envoyée" in label.text() for label in dry.findChildren(QLabel))

    restore = WriteConfirmDialog(recipe, _plan(recipe, kind="restore"))
    gui.windows.append(restore)
    assert restore.confirm_button.text() == "Restaurer"


def test_write_confirm_dialog_for_validated_recipe_needs_no_phrase(gui, tmp_path):
    path = write_recipe(tmp_path, recipe_dict())
    R.mark_validated(path, "ok", "2026-11-24")
    recipe = R.load_recipe_file(path).recipe
    dialog = WriteConfirmDialog(recipe, _plan(recipe))
    gui.windows.append(dialog)
    assert dialog.phrase_edit is None and dialog.confirm_button.isEnabled() and dialog.phrase() is None


def test_clear_dialog_shows_warning_and_needs_ack_and_phrase(gui, tmp_path):
    from valise.ecu.protocol import DtcRecord
    from valise.ecu.session import ClearPlan

    recipe = R.load_recipe_file(write_recipe(tmp_path, dict(DTC_BASE))).recipe
    plan = ClearPlan(recipe, [DtcRecord(bytes.fromhex("000001"), 0x2F)], dry_run=False)
    dialog = ClearDtcDialog(recipe, plan)
    gui.windows.append(dialog)
    texts = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert "Système de sécurité : corrige la cause avant d'effacer" in texts and "000001" in texts
    assert not dialog.confirm_button.isEnabled()
    dialog.ack_box.setChecked(True)
    assert not dialog.confirm_button.isEnabled()  # il manque la phrase
    dialog.phrase_edit.setText(PHRASE)
    assert dialog.confirm_button.isEnabled() and dialog.warning_acknowledged() and dialog.phrase() == PHRASE
    dialog.ack_box.setChecked(False)
    assert not dialog.confirm_button.isEnabled()


def test_validate_dialog_needs_note_and_valid_date(gui):
    dialog = ValidateDialog("Recette")
    gui.windows.append(dialog)
    assert not dialog.confirm_button.isEnabled()
    dialog.note_edit.setPlainText("  ")
    assert not dialog.confirm_button.isEnabled()
    dialog.note_edit.setPlainText("Vérifié")
    assert dialog.confirm_button.isEnabled()
    dialog.date_edit.setText("24/11/2026")
    assert not dialog.confirm_button.isEnabled()
    dialog.date_edit.setText("2026-11-24")
    assert dialog.values() == ("Vérifié", "2026-11-24")
