from datetime import date

import pytest

from valise import vin
from valise.connection import SIM_VIN

# VIN de référence dont la clé de contrôle (position 9) est connue.
VALID_X = "1M8GDM9AXKP042788"  # clé « X » (exemple classique)
VALID_1 = "11111111111111111"  # clé « 1 »


@pytest.mark.parametrize("text", [VALID_X, VALID_1, "VF1BR0C0BB6543210", SIM_VIN])
def test_valid_format(text):
    assert vin.is_valid_format(text)
    assert vin.format_errors(text) == []


@pytest.mark.parametrize(
    "text, fragment",
    [
        ("", "17 caractères"),
        ("VF1BR0C0BB654321", "16 saisis"),
        ("VF1BR0C0BB65432100", "18 saisis"),
        ("VF1BR0C0IB6543210", "I, O et Q"),
        ("VF1BR0C0OB6543210", "I, O et Q"),
        ("VF1BR0C0QB6543210", "I, O et Q"),
        ("VF1BR0C0B*6543210", "non autorisés"),
        ("VF1BR0C0Bé6543210", "non autorisés"),
    ],
)
def test_invalid_format(text, fragment):
    errors = vin.format_errors(text)
    assert errors and any(fragment in e for e in errors)
    assert not vin.is_valid_format(text)


def test_normalize_and_sanitize():
    assert vin.normalize(" vf1-br0c 0bb6543210 ") == "VF1BR0C0BB6543210"
    assert vin.sanitize("vf1 br0c0bb6543210") == ("VF1BR0C0BB6543210", False)
    clean, dropped = vin.sanitize("vf1br0c0bq6543210")
    assert "Q" not in clean and dropped
    assert vin.sanitize("A" * 40)[0] == "A" * 17
    assert vin.sanitize("é*!")[0] == ""


def test_check_digit():
    assert vin.compute_check_digit(VALID_X) == "X"
    assert vin.compute_check_digit(VALID_1) == "1"
    assert vin.check_digit_matches(VALID_X) is True
    wrong = VALID_X[:8] + "1" + VALID_X[9:]
    assert vin.check_digit_matches(wrong) is False
    assert vin.compute_check_digit(wrong) == "X"


def test_check_digit_not_computable_for_invalid_vin():
    assert vin.compute_check_digit("TROPCOURT") is None
    assert vin.compute_check_digit("VF1BR0C0IB6543210") is None
    assert vin.check_digit_matches("") is None


def test_check_digit_is_informative_not_blocking():
    # Un VIN au format correct mais à clé « fausse » reste valide (VIN européens).
    wrong = VALID_X[:8] + "1" + VALID_X[9:]
    info = vin.analyze(wrong)
    assert info.format_ok and info.check_digit_ok is False
    assert info.expected_check_digit == "X"


def test_manufacturer_from_small_table_only():
    assert vin.manufacturer("VF1BR0C0BB6543210") == "Renault"
    assert vin.manufacturer("WAUZZZ8V0EA000001") == "Audi"
    assert vin.manufacturer("WA1AAAAAAAA000001") == "Audi"
    assert vin.manufacturer("XYZ00000000000000") == "inconnu"
    assert vin.manufacturer("1M8GDM9AXKP042788") == "inconnu"


def test_model_year_letter_is_indicative():
    today = date(2026, 11, 24)
    base = "VF1BR0C0B{}6543210"
    assert vin.model_year_candidates(base.format("B"), today) == [2011, 1981]
    assert vin.model_year_candidates(base.format("E"), today) == [2014, 1984]
    assert vin.model_year_candidates(base.format("M"), today) == [2021, 1991]
    assert vin.model_year_candidates(base.format("1"), today) == [2001]
    assert vin.model_year_candidates(base.format("U"), today) == []  # lettre jamais utilisée
    assert vin.model_year_candidates("COURT", today) == []


def test_analyze_invalid_gives_errors_only():
    info = vin.analyze("abc")
    assert not info.format_ok and info.errors
    assert info.manufacturer == "inconnu" and info.year_candidates == []
    assert info.year_text() == "indéterminée"


def test_analyze_valid():
    info = vin.analyze("vf1br0c0bb6543210", today=date(2026, 11, 24))
    assert info.vin == "VF1BR0C0BB6543210" and info.format_ok
    assert info.manufacturer == "Renault"
    assert info.year_text() == "2011 (ou 1981)"


def test_same_vin():
    assert vin.same_vin("vf1 br0c0bb6543210", "VF1BR0C0BB6543210")
    assert not vin.same_vin("VF1BR0C0BB6543210", "VF1BR0C0BB6543211")
    assert vin.same_vin(None, "")
