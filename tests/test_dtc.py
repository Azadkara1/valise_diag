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
