import pytest

from valise.profiles import ProfileError, list_profiles, load_profile


def test_three_profiles_with_all_fields():
    profiles = {p.id: p for p in list_profiles()}
    assert set(profiles) == {"clio3", "a3_2014", "q3_2021"}
    for p in profiles.values():
        assert p.nom and p.marque and p.modele and p.notes and p.limites_obd


def test_fuel_and_year():
    for p in list_profiles():
        assert p.carburant == "diesel"
    assert load_profile("clio3").annee == 2011
    assert load_profile("a3_2014").annee == 2014
    assert load_profile("q3_2021").annee == 2021


def test_scope_limits_are_recorded():
    assert "DDT4All" in load_profile("clio3").limites_obd
    assert "révision" in load_profile("a3_2014").limites_obd
    assert "voyant moteur" in load_profile("q3_2021").notes.lower()


def test_unknown_profile_lists_known_ones():
    with pytest.raises(ProfileError, match="clio3"):
        load_profile("nope")
