"""Flux lecture / écriture / sauvegarde / restauration, avec le faux calculateur."""

import json

import pytest

from ecu_support import DTC_BASE, Bench, recipe_dict, write_recipe
from valise.ecu import recipe as R
from valise.ecu import safety
from valise.ecu.protocol import NegativeResponse, UdsError
from valise.ecu.safety import SafetyViolation
from valise.ecu.session import Checklist, EcuError
from valise.ecu.transport import TransportError

PHRASE = "JE COMPRENDS"


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.close()


@pytest.fixture
def dtc_bench(tmp_path):
    b = Bench(tmp_path, data=dict(DTC_BASE))
    yield b
    b.close()


def real_write(bench, phrase=PHRASE):
    with bench.session(False) as s:
        plan = s.prepare_write(bench.checklist)
        return s.commit_write(plan, phrase, bench.checklist)


# ---------------------------------------------------------------- lecture


def test_read_param(bench):
    with bench.session() as s:
        result = s.read()
    assert result.kind == "param" and result.value == b"\x00" and result.text == "00 (désactivé)"
    assert bench.ecu.received_sids()[0] == 0x10  # session étendue demandée par la recette


def test_read_dtcs(dtc_bench):
    with dtc_bench.session() as s:
        result = s.read()
    assert result.kind == "dtc" and [d.dtc_hex for d in result.dtcs] == ["000001", "000002"]
    assert result.text == "2 défaut(s) lu(s)"


def test_default_session_recipe_sends_no_session_request(tmp_path):
    b = Bench(tmp_path, data=recipe_dict(session_diagnostic="par_defaut"))
    with b.session() as s:
        s.read()
    assert b.ecu.received_sids() == [0x22]
    b.close()


def test_extended_session_is_closed_at_the_end(bench):
    with bench.session() as s:
        s.read()
    assert bench.ecu.received[0] == bytes([0x10, 0x03]) and bench.ecu.received[-1] == bytes([0x10, 0x01])
    assert bench.ecu.session == 0x01


def test_read_reads_only(bench):
    with bench.session(False) as s:
        s.read()
    assert set(bench.ecu.received_sids()) <= {0x10, 0x22}


# ---------------------------------------------------------------- dry-run


def test_dry_run_sends_nothing_that_writes(bench):
    with bench.session(True) as s:
        plan = s.prepare_write(bench.checklist)
        result = s.commit_write(plan, PHRASE, bench.checklist)
    assert result.sent is False and result.dry_run and result.verified is None
    assert bench.ecu.received_with(0x2E) == [] and bench.ecu.received_with(0x14) == []
    assert bench.value() == b"\x00"  # rien n'a changé
    assert plan.backup_file is None and not list(bench.backups.glob("*"))  # rien à sauvegarder
    text = bench.log.as_text()
    assert "NON ENVOYÉ" in text and "2E 12 34 01" in text and "essai à blanc" in text.lower()


def test_dry_run_is_recorded_and_unlocks_real_mode(bench):
    assert not bench.db.has_successful_dry_run("test_param", "write")
    bench.dry_run_write()
    assert bench.db.has_successful_dry_run("test_param", "write")
    runs = bench.db.list_ecu_runs("test_param")
    assert [(r["mode"], r["action"], r["ok"]) for r in runs if r["action"] == "write"] == [("dryrun", "write", 1)]


def test_preparing_alone_does_not_count_as_a_successful_dry_run(bench):
    with bench.session(True) as s:
        s.prepare_write(bench.checklist)  # sans commit
    assert not bench.db.has_successful_dry_run("test_param", "write")
    with pytest.raises(EcuError, match="Premier essai"):
        real_write(bench)


def test_first_real_write_is_refused_without_prior_dry_run(bench):
    with pytest.raises(EcuError, match="Premier essai de cette recette"):
        with bench.session(False) as s:
            s.prepare_write(bench.checklist)
    assert bench.ecu.received_with(0x2E) == [] and bench.value() == b"\x00"


# ---------------------------------------------------------------- écriture + sauvegarde


def test_real_write_with_backup_before_and_verification_after(bench):
    bench.dry_run_write()
    bench.log.clear()
    with bench.session(False) as s:
        plan = s.prepare_write(bench.checklist)
        # après l'étape 3, AVANT l'écriture : la sauvegarde existe déjà (fichier + base)
        assert plan.backup_file is not None and plan.backup_file.exists()
        assert bench.ecu.received_with(0x2E) == []
        assert plan.value_before == b"\x00" and plan.value_new == b"\x01"
        result = s.commit_write(plan, PHRASE, bench.checklist)

    assert result.sent and result.verified is True and result.value_after == b"\x01"
    assert bench.value() == b"\x01"
    assert bench.ecu.received_with(0x2E) == [bytes([0x2E, 0x12, 0x34, 0x01])]  # UN seul paramètre, UNE écriture

    # sauvegarde : nom <date>_<recette>.json dans le dossier de sauvegardes, contenu complet
    files = list(bench.backups.glob("*_test_param.json"))
    assert files == [plan.backup_file]
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data["recette"] == "test_param" and data["did"] == "1234" and data["valeur"] == "00"
    assert data["adresse_requete"] == "7A0" and data["adresse_reponse"] == "7A8" and data["date"]
    row = bench.db.latest_ecu_backup("test_param")
    assert row["value_hex"] == "00" and row["file_path"] == str(files[0]) and row["restored_at"] is None

    # journal : étapes dans l'ordre (lecture avant sauvegarde avant écriture avant relecture)
    log = bench.log.as_text()
    order = [log.index(m) for m in ("Étape 2", "Étape 3", "Étape 6", "Étape 7")]
    assert order == sorted(order)
    assert "TX" in log and "2E 12 34 01" in log and "6E 12 34" in log


def test_write_status_is_never_changed_automatically(bench):
    bench.dry_run_write()
    real_write(bench)
    assert R.load_recipe_file(bench.recipe.path).recipe.statut == "NON_VERIFIE"
    assert json.loads(bench.recipe.path.read_text(encoding="utf-8"))["statut"] == "NON_VERIFIE"


def test_write_checklist_is_mandatory(bench):
    bench.dry_run_write()
    for partial in (None, Checklist(), Checklist(True, False), Checklist(False, True)):
        with pytest.raises(EcuError, match="Checklist incomplète"):
            with bench.session(False) as s:
                s.prepare_write(partial)
    assert bench.ecu.received_with(0x2E) == [] and bench.value() == b"\x00"
    assert not list(bench.backups.glob("*"))


def test_commit_rechecks_checklist_and_phrase(bench):
    bench.dry_run_write()
    with bench.session(False) as s:
        plan = s.prepare_write(bench.checklist)
        with pytest.raises(EcuError, match="Checklist"):
            s.commit_write(plan, PHRASE, Checklist(True, False))
        with pytest.raises(SafetyViolation, match="JE COMPRENDS"):
            s.commit_write(plan, None, bench.checklist)
    assert bench.ecu.received_with(0x2E) == [] and bench.value() == b"\x00"


@pytest.mark.parametrize("typed", ["", "je comprends", "JE COMPRENDS PAS", "OUI", "JE  COMPRENDS", None])
def test_unverified_recipe_needs_the_exact_phrase(bench, typed):
    bench.dry_run_write()
    with pytest.raises(SafetyViolation, match="JE COMPRENDS"):
        real_write(bench, typed)
    assert bench.ecu.received_with(0x2E) == [] and bench.value() == b"\x00"


def test_validated_recipe_does_not_ask_for_the_phrase(tmp_path):
    path = write_recipe(tmp_path / "r", recipe_dict())
    R.mark_validated(path, "Vérifiée sur le véhicule", "2026-11-24")
    b = Bench(tmp_path, data=recipe_dict(statut="VALIDE", notes_validation="Vérifiée",
                                         date_validation="2026-11-24"))
    b.dry_run_write()
    result = real_write(b, phrase=None)
    assert result.sent and result.verified
    b.close()


def test_value_changed_since_backup_aborts_before_writing(bench):
    bench.dry_run_write()
    with bench.session(False) as s:
        plan = s.prepare_write(bench.checklist)
        bench.ecu.params[bytes.fromhex("1234")] = b"\x05"  # modifié entre-temps
        with pytest.raises(EcuError, match="a changé depuis la sauvegarde"):
            s.commit_write(plan, PHRASE, bench.checklist)
    assert bench.ecu.received_with(0x2E) == []


def test_plan_mode_must_match_session_mode(bench):
    bench.dry_run_write()
    with bench.session(True) as s:
        plan = s.prepare_write(bench.checklist)
    with bench.session(False) as s2:
        with pytest.raises(EcuError, match="mode"):
            s2.commit_write(plan, PHRASE, bench.checklist)


def test_verification_failure_is_reported_not_hidden(bench):
    bench.dry_run_write()
    bench.ecu._write_did = lambda p: bytes([0x6E, p[1], p[2]])  # accepte mais n'écrit pas
    result = real_write(bench)
    assert result.sent and result.verified is False and result.value_after == b"\x00"
    runs = [r for r in bench.db.list_ecu_runs("test_param") if r["mode"] == "real" and r["action"] == "write"]
    assert runs[-1]["ok"] == 0 and "relecture diffère" in runs[-1]["summary"]


def test_only_one_parameter_is_ever_written(bench):
    bench.ecu.params[bytes.fromhex("9999")] = b"\x07"
    bench.dry_run_write()
    real_write(bench)
    assert bench.ecu.params[bytes.fromhex("9999")] == b"\x07"
    assert len(bench.ecu.received_with(0x2E)) == 1


# ---------------------------------------------------------------- restauration


def test_restore_puts_the_backup_back(bench):
    bench.dry_run_write()
    real_write(bench)
    assert bench.value() == b"\x01"

    with bench.session(False) as s:
        plan = s.prepare_restore(bench.checklist)
        assert plan.kind == "restore" and plan.value_new == b"\x00" and plan.value_before == b"\x01"
        result = s.commit_write(plan, PHRASE, bench.checklist)
    assert result.sent and result.verified and bench.value() == b"\x00"
    assert bench.db.latest_ecu_backup("test_param", "param")["value_hex"] == "01"  # sauvegarde de la valeur écrasée
    restored = [r for r in bench.db.list_ecu_backups("test_param") if r["restored_at"]]
    assert len(restored) == 1 and restored[0]["value_hex"] == "00"
    assert len(list(bench.backups.glob("*_test_param.json"))) == 2  # l'avant-restauration est aussi sauvegardé


def test_restore_without_backup(bench):
    bench.dry_run_write()
    with pytest.raises(EcuError, match="Aucune sauvegarde"):
        with bench.session(False) as s:
            s.prepare_restore(bench.checklist)


def test_restore_needs_checklist_and_phrase_too(bench):
    bench.dry_run_write()
    real_write(bench)
    with pytest.raises(EcuError, match="Checklist"):
        with bench.session(False) as s:
            s.prepare_restore(None)
    with bench.session(False) as s:
        plan = s.prepare_restore(bench.checklist)
        with pytest.raises(SafetyViolation):
            s.commit_write(plan, "non", bench.checklist)
    assert bench.value() == b"\x01"


def test_restore_in_dry_run_changes_nothing(bench):
    bench.dry_run_write()
    real_write(bench)
    with bench.session(True) as s:
        plan = s.prepare_restore(bench.checklist)
        result = s.commit_write(plan, PHRASE, bench.checklist)
    assert result.sent is False and bench.value() == b"\x01"
    assert bench.db.latest_ecu_backup("test_param") is not None  # toujours restaurable


# ---------------------------------------------------------------- arrêt sur réponse négative


def test_negative_response_on_write_stops_the_flow(bench):
    bench.dry_run_write()
    bench.ecu.fail_next(0x2E, 0x22)
    with pytest.raises(NegativeResponse, match="conditions non remplies"):
        real_write(bench)
    assert bench.value() == b"\x00"
    assert len(bench.ecu.received_with(0x2E)) == 1  # pas de nouvelle tentative
    assert 0x27 not in bench.ecu.received_sids()
    runs = [r for r in bench.db.list_ecu_runs("test_param") if r["mode"] == "real"]
    assert runs[-1]["ok"] == 0 and "conditions non remplies" in runs[-1]["summary"]
    assert "ERR" in bench.log.as_text() and "NRC 0x22" in bench.log.as_text()
    assert bench.ecu.received[-1] == bytes([0x10, 0x01])  # la session est tout de même refermée


def test_negative_response_while_reading_current_value_stops_before_any_write(bench):
    bench.dry_run_write()
    bench.ecu.fail_next(0x22, 0x31)
    with pytest.raises(NegativeResponse, match="hors plage"):
        real_write(bench)
    assert bench.ecu.received_with(0x2E) == []
    assert not list(bench.backups.glob("*"))


def test_negative_response_on_session_stops(bench):
    bench.ecu.fail_next(0x10, 0x22)
    with pytest.raises(NegativeResponse):
        with bench.session() as s:
            s.read()
    assert bench.ecu.received_sids() == [0x10]


def test_session_not_supported_in_default_session(tmp_path):
    ecu_recipe = recipe_dict(session_diagnostic="par_defaut")
    b = Bench(tmp_path, data=ecu_recipe)
    b.ecu.write_needs_extended = True
    b.dry_run_write()  # écriture à blanc : jamais envoyée, donc pas de refus
    with pytest.raises(NegativeResponse, match="session active"):
        real_write(b)
    assert b.value() == b"\x00"
    b.close()


@pytest.mark.parametrize("nrc", [0x33, 0x35, 0x36, 0x37])
def test_security_refusal_is_explained_and_not_bypassed(bench, nrc):
    bench.dry_run_write()
    bench.ecu.fail_next(0x2E, nrc)
    with pytest.raises(NegativeResponse) as info:
        real_write(bench)
    assert "accès sécurisé" in str(info.value) and "contourné" in str(info.value)
    assert 0x27 not in bench.ecu.received_sids() and len(bench.ecu.received_with(0x2E)) == 1


def test_wrong_ecu_address_stops_with_no_data(tmp_path):
    b = Bench(tmp_path)
    b.ecu.request_id = 0x7B0
    with pytest.raises(TransportError, match="NO DATA"):
        with b.session() as s:
            s.read()
    assert b.ecu.received == []
    b.close()


def test_unexpected_response_stops(bench):
    bench.ecu.handle = lambda p: bytes([0x41, 0x00])
    with pytest.raises(UdsError):
        with bench.session() as s:
            s.read()


def test_the_module_never_sends_0x27_in_any_flow(bench, tmp_path):
    bench.dry_run_write()
    real_write(bench)
    with bench.session(False) as s:
        s.commit_write(s.prepare_restore(bench.checklist), PHRASE, bench.checklist)
    assert set(bench.ecu.received_sids()) <= safety.ALLOWED_SERVICES
    assert 0x27 not in bench.ecu.received_sids()


# ---------------------------------------------------------------- effacement de DTC


def test_clear_dtc_dry_run_then_real_with_backup_and_warning(dtc_bench):
    b = dtc_bench
    b.dry_run_clear()
    assert b.ecu.received_with(0x14) == [] and len(b.ecu.dtcs) == 2

    with b.session(False) as s:
        plan = s.prepare_clear(b.checklist)
        assert [d.dtc_hex for d in plan.dtcs_before] == ["000001", "000002"]
        assert plan.backup_file.exists() and b.ecu.received_with(0x14) == []  # sauvegarde AVANT l'effacement
        result = s.commit_clear(plan, PHRASE, True, b.checklist)

    assert result.sent and result.dtcs_after == [] and b.ecu.dtcs == []
    assert b.ecu.received_with(0x14) == [bytes([0x14, 0xFF, 0xFF, 0xFF])]
    saved = json.loads(plan.backup_file.read_text(encoding="utf-8"))
    assert saved["type"] == "dtc" and [d["dtc"] for d in saved["defauts"]] == ["000001", "000002"]
    assert b.db.latest_ecu_backup("test_dtc", "dtc")["dtc_json"]


def test_clear_dtc_requires_warning_ack_checklist_phrase_and_prior_dry_run(dtc_bench):
    b = dtc_bench
    with pytest.raises(EcuError, match="Premier essai"):
        with b.session(False) as s:
            s.prepare_clear(b.checklist)
    b.dry_run_clear()
    with pytest.raises(EcuError, match="Checklist"):
        with b.session(False) as s:
            s.prepare_clear(None)
    with b.session(False) as s:
        plan = s.prepare_clear(b.checklist)
        with pytest.raises(EcuError, match="Système de sécurité : corrige la cause avant d'effacer"):
            s.commit_clear(plan, PHRASE, False, b.checklist)
        with pytest.raises(SafetyViolation, match="JE COMPRENDS"):
            s.commit_clear(plan, "", True, b.checklist)
        with pytest.raises(EcuError, match="Checklist"):
            s.commit_clear(plan, PHRASE, True, None)
    assert b.ecu.received_with(0x14) == [] and len(b.ecu.dtcs) == 2


def test_clear_negative_response_stops(dtc_bench):
    b = dtc_bench
    b.dry_run_clear()
    b.ecu.fail_next(0x14, 0x22)
    with pytest.raises(NegativeResponse):
        with b.session(False) as s:
            plan = s.prepare_clear(b.checklist)
            s.commit_clear(plan, PHRASE, True, b.checklist)
    assert len(b.ecu.dtcs) == 2


def test_wrong_action_is_refused(bench, dtc_bench):
    with pytest.raises(EcuError, match="opération impossible"):
        with bench.session() as s:
            s.prepare_clear(bench.checklist)
    with pytest.raises(EcuError, match="opération impossible"):
        with dtc_bench.session() as s:
            s.prepare_write(dtc_bench.checklist)


def test_read_only_recipe_cannot_write(tmp_path):
    b = Bench(tmp_path, data=recipe_dict(action="lire_param", ecriture=None))
    with pytest.raises(EcuError, match="opération impossible"):
        with b.session() as s:
            s.prepare_write(b.checklist)
    assert b.ecu.received == []
    b.close()


# ---------------------------------------------------------------- refus au chargement


def test_forbidden_recipe_never_reaches_a_session(tmp_path):
    item = R.load_recipe_file(write_recipe(tmp_path, recipe_dict(categorie="immobiliseur")))
    assert item.recipe is None and item.state == R.REJECTED  # aucune recette => aucune session possible


def test_incomplete_recipe_never_reaches_a_session(tmp_path):
    data = recipe_dict()
    data["lecture"]["did"] = "A_RENSEIGNER"
    item = R.load_recipe_file(write_recipe(tmp_path, data))
    assert item.recipe is None and item.state == R.INCOMPLETE


# ---------------------------------------------------------------- journal


def test_journal_contains_hex_frames_with_timestamps_and_exports(bench, tmp_path):
    with bench.session() as s:
        s.read()
    text = bench.log.as_text()
    assert "TX" in text and "RX" in text and "22 12 34" in text and "62 12 34 00" in text
    assert text.splitlines()[0].startswith("[")
    path = bench.log.export(tmp_path / "journal.txt", header=["Recette : test_param"])
    assert "62 12 34 00" in path.read_text(encoding="utf-8")
