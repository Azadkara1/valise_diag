import pytest

from valise.profiles import ProfileError, list_profiles, load_profile


def test_profiles_have_all_fields():
    profiles = {p.id: p for p in list_profiles()}
    assert set(profiles) == {"clio3", "a3_2014", "q3_2021", "peugeot"}
    for p in profiles.values():
        assert p.nom and p.marque and p.modele and p.notes and p.limites_obd


def test_fuel_and_year():
    for p in list_profiles():
        assert p.carburant in ("diesel", None)
    assert load_profile("clio3").annee == 2011
    assert load_profile("a3_2014").annee == 2014
    assert load_profile("q3_2021").annee == 2021


def test_generic_peugeot_profile_leaves_model_open():
    p = load_profile("peugeot")
    assert p.marque == "Peugeot"
    # modèle, année et carburant ne sont pas inventés
    assert p.annee is None and p.carburant is None
    assert p.annee_affichee == "inconnue" and p.carburant_affiche == "inconnu"


def test_scope_limits_are_recorded():
    assert "DDT4All" in load_profile("clio3").limites_obd
    assert "révision" in load_profile("a3_2014").limites_obd
    assert "voyant moteur" in load_profile("q3_2021").notes.lower()
    peugeot = load_profile("peugeot").limites_obd
    # dates d'obligation de l'EOBD en Europe et renvoi vers la table constructeur
    assert "2001" in peugeot and "2004" in peugeot
    assert "dtc_constructeur/peugeot.json" in peugeot


def test_unknown_profile_lists_known_ones():
    with pytest.raises(ProfileError, match="clio3"):
        load_profile("nope")
