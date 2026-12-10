import json

import pytest

from ecu_support import BASE, DTC_BASE, recipe_dict, write_recipe
from valise.ecu import recipe as R
from valise.ecu import safety


def load(tmp_path, data, name=None):
    return R.load_recipe_file(write_recipe(tmp_path, data, name))


# ---------------------------------------------------------------- modèles livrés


def test_shipped_templates_are_incomplete_not_usable():
    loaded = {item.path.stem: item for item in R.load_recipes()}
    assert set(loaded) == {"clio3_bip_ceinture", "a3_reset_revision", "dtc_calculateur_generique",
                           "peugeot_dtc_calculateur"}
    for item in loaded.values():
        assert item.state == R.INCOMPLETE and not item.usable and item.recipe is None
        assert item.problems and all(p.startswith("champ à renseigner") for p in item.problems)
    problems = " ".join(loaded["clio3_bip_ceinture"].problems)
    for field in ("calculateur.adresse_requete", "calculateur.adresse_reponse", "lecture.did",
                  "ecriture.valeur", "protocole", "source"):
        assert field in problems
    assert loaded["clio3_bip_ceinture"].statut == "NON_VERIFIE"
    assert loaded["clio3_bip_ceinture"].profil_vehicule == "clio3"
    assert loaded["a3_reset_revision"].profil_vehicule == "a3_2014"
    assert loaded["peugeot_dtc_calculateur"].profil_vehicule == "peugeot"
    # le modèle Peugeot prévient que PSA utilise souvent KWP2000, non implémenté
    assert "KWP2000" in json.loads(
        (R.RECIPES_DIR / "peugeot_dtc_calculateur.json").read_text(encoding="utf-8")
    )["_commentaire"]


def test_shipped_templates_contain_no_invented_values():
    for path in R.RECIPES_DIR.glob("*.json"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        assert raw["statut"] == "NON_VERIFIE" and raw["notes_validation"] == ""
        flat = json.dumps({k: v for k, v in raw.items() if not k.startswith("_")})
        # aucune adresse / identifiant / valeur hexadécimale : uniquement des A_RENSEIGNER
        for section in ("calculateur", "lecture", "ecriture"):
            for value in (raw.get(section) or {}).values():
                assert value == "A_RENSEIGNER", (path.name, section, value)
        assert raw["protocole"] == raw["source"] == "A_RENSEIGNER"
        assert flat


# ---------------------------------------------------------------- recette valide


def test_valid_recipe_loads(tmp_path):
    item = load(tmp_path, recipe_dict())
    assert item.state == R.OK and item.usable and not item.problems
    r = item.recipe
    assert (r.id, r.request_id, r.response_id) == ("test_param", 0x7A0, 0x7A8)
    assert r.did == bytes.fromhex("1234") and r.new_value == b"\x01"
    assert r.statut == "NON_VERIFIE" and not r.validated and r.writes
    assert r.describe_value(b"\x01") == "01 (activé)" and r.describe_value(b"\x07") == "07"


def test_dtc_recipe_loads(tmp_path):
    r = load(tmp_path, DTC_BASE).recipe
    assert r.status_mask == 0xFF and r.dtc_group == bytes.fromhex("FFFFFF") and r.did is None


def test_read_only_recipes(tmp_path):
    ok = load(tmp_path, recipe_dict(action="lire_param", ecriture=None))
    assert ok.usable and not ok.recipe.writes
    with_write = load(tmp_path, recipe_dict(action="lire_param"), "x")
    assert with_write.state == R.REJECTED and "ecriture" in " ".join(with_write.problems)


# ---------------------------------------------------------------- interdits


@pytest.mark.parametrize("category", [
    "immobiliseur", "Immobilisateur", "kilometrage", "Kilométrage", "cles", "clés", "Clé",
    "fap", "FAP/EGR", "egr", "licence", "Licences", "kilométrage (compteur)",
])
def test_forbidden_category_is_rejected_at_load(tmp_path, category):
    item = load(tmp_path, recipe_dict(categorie=category))
    assert item.state == R.REJECTED and not item.usable and item.recipe is None
    assert "interdite" in item.problems[0].lower()
    assert "Non pris en charge" in item.problems[0]


def test_forbidden_topic_is_also_detected_in_name_and_id(tmp_path):
    assert load(tmp_path, recipe_dict(nom="Reset FAP"), "a").state == R.REJECTED
    assert load(tmp_path, recipe_dict(id="reset_egr"), "b").state == R.REJECTED
    assert load(tmp_path, recipe_dict(nom="Remise à zéro du kilométrage"), "c").state == R.REJECTED
    # une recette interdite reste rejetée même si elle est aussi incomplète
    incomplete = recipe_dict(categorie="immobiliseur")
    incomplete["calculateur"]["adresse_requete"] = "A_RENSEIGNER"
    assert load(tmp_path, incomplete, "d").state == R.REJECTED


def test_forbidden_check_does_not_hit_innocent_words(tmp_path):
    assert load(tmp_path, recipe_dict(categorie="confort", nom="Bip de rappel de ceinture")).usable


def test_suppressing_a_warning_lamp_is_refused(tmp_path):
    item = load(tmp_path, recipe_dict(nom="Désactiver le voyant airbag"))
    assert item.state == R.REJECTED and "voyant" in item.problems[0]
    assert safety.suppresses_warning_lamp("Masquer le voyant moteur")
    assert not safety.suppresses_warning_lamp("Remise à zéro de l'indicateur de révision")


# ---------------------------------------------------------------- incomplète


@pytest.mark.parametrize("path_in_recipe", [
    ("calculateur", "adresse_requete"), ("calculateur", "adresse_reponse"), ("calculateur", "nom"),
    ("protocole",), ("session_diagnostic",), ("source",), ("profil_vehicule",),
    ("lecture", "did"), ("ecriture", "did"), ("ecriture", "valeur"),
])
def test_any_placeholder_makes_the_recipe_unusable(tmp_path, path_in_recipe):
    data = recipe_dict()
    node = data
    for key in path_in_recipe[:-1]:
        node = node[key]
    node[path_in_recipe[-1]] = "A_RENSEIGNER"
    item = load(tmp_path, data)
    assert item.state == R.INCOMPLETE and not item.usable and item.recipe is None
    assert ".".join(path_in_recipe) in " ".join(item.problems)


def test_placeholder_is_case_and_space_insensitive(tmp_path):
    data = recipe_dict()
    data["source"] = "  a_renseigner "
    assert load(tmp_path, data).state == R.INCOMPLETE


def test_missing_required_field_is_rejected_not_silently_accepted(tmp_path):
    data = recipe_dict()
    del data["source"]
    item = load(tmp_path, data)
    assert item.state == R.REJECTED and "source" in " ".join(item.problems)


# ---------------------------------------------------------------- schéma


@pytest.mark.parametrize("change, fragment", [
    ({"calculateur": {**BASE["calculateur"], "adresse_requete": "7A"}}, "adresse_requete"),
    ({"calculateur": {**BASE["calculateur"], "adresse_requete": "800"}}, "0x7FF"),
    ({"calculateur": {**BASE["calculateur"], "adresse_reponse": "ZZZ"}}, "adresse_reponse"),
    ({"protocole": "CAN_29bit_500k"}, "protocole"),
    ({"session_diagnostic": "programmation"}, "programmation"),
    ({"action": "flasher"}, "action"),
    ({"statut": "OK"}, "statut"),
    ({"id": "Mauvais Id"}, "id"),
    ({"lecture": {"did": "12"}}, "lecture.did"),
    ({"ecriture": {"did": "1235", "valeur": "01"}}, "identiques"),
    ({"ecriture": {"did": "1234", "valeur": "0"}}, "valeur"),
    ({"ecriture": {"did": "1234", "valeur": "0102030405"}}, "trop longue"),
    ({"extra": 1}, "inconnu"),
    ({"lecture": {"did": "1234", "bidon": 1}}, "inconnu"),
    ({"statut": "VALIDE"}, "VALIDE sans note"),
    ({"statut": "VALIDE", "notes_validation": "ok", "date_validation": "hier"}, "VALIDE sans note"),
])
def test_schema_errors_are_rejected_with_a_reason(tmp_path, change, fragment):
    item = load(tmp_path, recipe_dict(**change))
    assert item.state == R.REJECTED and not item.usable
    assert fragment in " ".join(item.problems), item.problems


def test_missing_section_and_bad_json(tmp_path):
    data = recipe_dict()
    del data["calculateur"]
    assert load(tmp_path, data, "a").state == R.REJECTED
    bad = tmp_path / "casse.json"
    bad.write_text("{pas du json", encoding="utf-8")
    assert R.load_recipe_file(bad).state == R.REJECTED
    arr = tmp_path / "liste.json"
    arr.write_text("[1, 2]", encoding="utf-8")
    assert R.load_recipe_file(arr).state == R.REJECTED


def test_comment_keys_are_allowed(tmp_path):
    data = recipe_dict(_commentaire="a compléter")
    data["lecture"]["_aide"] = "texte"
    assert load(tmp_path, data).usable


def test_security_session_programming_is_never_accepted(tmp_path):
    for session in ("programmation", "securise", "0x02", ""):
        assert load(tmp_path, recipe_dict(session_diagnostic=session), session or "vide").state == R.REJECTED


# ---------------------------------------------------------------- validation manuelle


def test_mark_validated_requires_note_and_writes_date(tmp_path):
    path = write_recipe(tmp_path, recipe_dict())
    with pytest.raises(ValueError, match="note"):
        R.mark_validated(path, "  ")
    assert R.load_recipe_file(path).recipe.statut == "NON_VERIFIE"  # rien n'a changé

    R.mark_validated(path, "Vérifié sur le véhicule, source relue", "2026-11-24")
    recipe = R.load_recipe_file(path).recipe
    assert recipe.validated and recipe.statut == "VALIDE"
    assert recipe.date_validation == "2026-11-24" and "source relue" in recipe.notes_validation

    with pytest.raises(ValueError, match="date"):
        R.mark_validated(path, "note", "24/11/2026")
    R.mark_unverified(path)
    assert not R.load_recipe_file(path).recipe.validated


def test_mark_validated_defaults_to_today(tmp_path):
    from datetime import date

    path = write_recipe(tmp_path, recipe_dict())
    R.mark_validated(path, "note")
    assert R.load_recipe_file(path).recipe.date_validation == date.today().isoformat()


def test_incomplete_recipe_cannot_be_validated(tmp_path):
    path = write_recipe(tmp_path, recipe_dict(source="A_RENSEIGNER"))
    with pytest.raises(ValueError, match="incomplète"):
        R.mark_validated(path, "note")
    assert json.loads(path.read_text(encoding="utf-8"))["statut"] == "NON_VERIFIE"


def test_load_recipes_missing_folder(tmp_path):
    assert R.load_recipes(tmp_path / "absent") == []
