import pytest
from obd.codes import DTC

from valise import dtc
from valise.connection import FREEZE_PIDS, LIVE_PIDS, DtcReadout, SimBackend


def test_generic_code_gets_french_label():
    assert "catalyseur" in dtc.describe("P0420")
    assert dtc.describe("P0171") == "Mélange trop pauvre (banque 1)"


def test_untranslated_generic_code_shows_english_with_mention():
    fr = dtc.load_fr_labels()
    code = next(c for c in DTC if c.startswith("P0") and c not in fr)
    assert dtc.describe(code) == f"{DTC[code]} (non traduit)"


def test_manufacturer_code_never_gets_a_label():
    assert dtc.describe("P1234") == "code constructeur, libellé inconnu"
    assert dtc.describe("U1000") == dtc.LABEL_MANUFACTURER
    # même si une table (FR ici) en fournissait un : on n'invente rien
    assert dtc.describe("P1234", fr_labels={"P1234": "inventé"}) == dtc.LABEL_MANUFACTURER


def test_unknown_generic_code():
    assert "P09FF" not in DTC
    assert dtc.describe("P09FF", fr_labels={}) == dtc.LABEL_UNKNOWN


# ------------------------------------------- libellés constructeur par marque


def test_manufacturer_code_names_the_brand():
    assert dtc.describe("P1234", marque="Peugeot") == "code constructeur Peugeot, libellé inconnu"
    assert dtc.describe("P1234", marque=None) == dtc.LABEL_MANUFACTURER


def test_manufacturer_table_is_used_when_filled():
    table = {"P1234": "Libellé repris de ma source"}
    assert dtc.describe("P1234", marque="Peugeot", marque_labels=table) == table["P1234"]
    # un code absent de la table reste sans libellé
    assert dtc.describe("P1435", marque="Peugeot", marque_labels=table) == \
        "code constructeur Peugeot, libellé inconnu"


def test_manufacturer_table_never_overrides_a_generic_code():
    label = dtc.describe("P0420", marque="Peugeot", marque_labels={"P0420": "inventé"})
    assert "catalyseur" in label


def test_shipped_manufacturer_tables_are_empty():
    """Aucun libellé constructeur n'est fourni par le projet (règle : rien d'inventé)."""
    directory = dtc.DATA_DIR / dtc.MANUFACTURER_DIR_NAME
    files = sorted(directory.glob("*.json"))
    assert files, "aucune table constructeur livrée"
    for path in files:
        assert dtc.load_manufacturer_labels(path.stem, directory) == {}


def test_peugeot_table_is_found_and_empty():
    assert dtc.load_manufacturer_labels("Peugeot") == {}
    assert dtc.load_manufacturer_labels("marque sans fichier") == {}
    assert dtc.load_manufacturer_labels(None) == {}


def test_brand_slug_ignores_case_and_accents():
    assert dtc.brand_slug("Peugeot") == "peugeot"
    assert dtc.brand_slug("Citroën") == "citroen"
    assert dtc.brand_slug("Mercedes-Benz") == "mercedes-benz"


def test_manufacturer_labels_read_from_a_directory(tmp_path):
    (tmp_path / "peugeot.json").write_text(
        '{"_source": "doc", "p1234": "Libellé de test"}', encoding="utf-8")
    labels = dtc.load_manufacturer_labels("Peugeot", tmp_path)
    assert labels == {"P1234": "Libellé de test"}


def test_scan_labels_manufacturer_codes_with_the_brand():
    backend = SimBackend("P1234")
    backend.connect()
    result = dtc.scan(backend, marque="Peugeot")
    assert [e.label for e in result.entries if e.code == "P1234"] == \
        ["code constructeur Peugeot, libellé inconnu"]


@pytest.mark.parametrize(
    "code, expected",
    [
        ("P0420", False), ("P0A80", False), ("P2002", False), ("P3400", False),
        ("P1000", True), ("P1xyz".replace("xyz", "234"), True),
        ("P3000", True), ("P3399", True),
        ("U0100", False), ("U1000", True), ("U2100", True),
        ("B0001", False), ("B1000", True), ("C0035", False), ("C1000", True),
    ],
)
def test_is_manufacturer_code(code, expected):
    assert dtc.is_manufacturer_code(code) is expected


def test_fr_file_only_contains_generic_codes():
    labels = dtc.load_fr_labels()
    assert len(labels) > 150
    assert not [c for c in labels if dtc.is_manufacturer_code(c)]


def test_pid_tables_match_python_obd():
    import obd

    for name in {*FREEZE_PIDS, *LIVE_PIDS}:
        assert obd.commands[name] is not None


def test_scan_builds_entries_and_freeze_frame():
    backend = SimBackend("P0171 + P0300")
    backend.connect()
    result = dtc.scan(backend)
    assert result.codes("stored") == ["P0171", "P0300"]
    assert result.freeze_frame is not None and result.freeze_frame.dtc == "P0300"
    assert result.pending_available and result.permanent_available


def test_scan_without_dtc_skips_freeze_frame():
    backend = SimBackend("aucun défaut")
    backend.connect()
    result = dtc.scan(backend)
    assert result.is_empty and result.freeze_frame is None


def test_build_entries_marks_unavailable_modes():
    entries = dtc.build_entries(DtcReadout(stored=["P0420"], pending=None, permanent=None))
    assert [(e.kind, e.code) for e in entries] == [("stored", "P0420")]
