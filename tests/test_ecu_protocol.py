import pytest

from valise.ecu import safety
from valise.ecu.protocol import NRC_FR, DtcRecord, NegativeResponse, UdsClient, UdsError
from valise.ecu.safety import SafetyViolation
from valise.ecu.sim_ecu import SIM_DTCS, SimEcu, SimLink
from valise.ecu.transport import FrameLog, LinkConfig

DID = bytes.fromhex("1234")


def make_client(dry_run=False, **ecu_kwargs):
    ecu = SimEcu(0x7A0, 0x7A8, params={DID: b"\x00"}, dtcs=list(SIM_DTCS), **ecu_kwargs)
    log = FrameLog()
    link = SimLink(ecu, log)
    link.open(LinkConfig("CAN_11bit_500k", 0x7A0, 0x7A8))
    return UdsClient(link, log, dry_run=dry_run), ecu, log


# ---------------------------------------------------------------- liste blanche


def test_security_access_0x27_is_never_sent():
    client, ecu, _ = make_client()
    with pytest.raises(SafetyViolation, match="0x27") as info:
        client.request(bytes([0x27, 0x01]))
    assert "contourné" in str(info.value)
    assert ecu.received == []  # rien n'est parti sur la liaison


@pytest.mark.parametrize("sid", [0x11, 0x2F, 0x31, 0x34, 0x36, 0x37, 0x85, 0x00])
def test_services_outside_the_whitelist_are_refused(sid):
    client, ecu, _ = make_client()
    with pytest.raises(SafetyViolation, match="non autorisé"):
        client.request(bytes([sid, 0x01]))
    assert ecu.received == []


@pytest.mark.parametrize("sub", [0x02, 0x04, 0x40, 0x00])
def test_only_default_and_extended_sessions_are_allowed(sub):
    client, ecu, _ = make_client()
    with pytest.raises(SafetyViolation, match="programmation"):
        client.session_control(sub)
    assert ecu.received == []


def test_allowed_services_are_exactly_the_six_standard_ones():
    assert safety.ALLOWED_SERVICES == {0x10, 0x14, 0x19, 0x22, 0x2E, 0x3E}
    assert 0x27 not in safety.ALLOWED_SERVICES


def test_empty_request_is_refused():
    client, _, _ = make_client()
    with pytest.raises(SafetyViolation):
        client.request(b"")


# ---------------------------------------------------------------- services


def test_session_control_and_tester_present():
    client, ecu, _ = make_client()
    client.session_control(0x03)
    assert ecu.session == 0x03
    client.tester_present()
    assert ecu.received == [bytes([0x10, 0x03]), bytes([0x3E, 0x00])]


def test_read_did_returns_the_data_only():
    client, _, _ = make_client()
    assert client.read_did(DID) == b"\x00"


def test_write_did_then_read_back():
    client, ecu, _ = make_client()
    assert client.write_did(DID, b"\x01") is True
    assert client.read_did(DID) == b"\x01"
    assert ecu.received_with(0x2E) == [bytes([0x2E, 0x12, 0x34, 0x01])]


def test_read_dtcs_decodes_records_and_applies_the_status_mask():
    client, _, _ = make_client()
    records = client.read_dtcs(0xFF)
    assert [(r.dtc_hex, r.status) for r in records] == [("000001", 0x2F), ("000002", 0x08)]
    only_pending = client.read_dtcs(0x04)  # le masque filtre : seul le premier DTC a ce bit
    assert [r.dtc_hex for r in only_pending] == ["000001"]
    assert client.read_dtcs(0x80) == []


def test_clear_dtcs():
    client, ecu, _ = make_client()
    assert client.clear_dtcs(bytes.fromhex("FFFFFF")) is True
    assert ecu.dtcs == []


def test_dtc_record_decoding():
    record = DtcRecord(bytes.fromhex("042000"), 0x09)
    assert record.dtc_hex == "042000" and record.indicative_code == "P0420"
    assert "défaut présent (testFailed)" in record.status_flags
    assert "défaut confirmé" in record.status_flags and len(record.status_flags) == 2
    assert "indicatif P0420" in record.describe()
    assert DtcRecord(bytes.fromhex("C1A200"), 0x00).indicative_code == "U01A2"
    assert DtcRecord(bytes.fromhex("000001"), 0x00).status_flags == []


# ---------------------------------------------------------------- réponses négatives


def test_negative_response_stops_with_a_clear_french_message():
    client, ecu, _ = make_client()
    ecu.fail_next(0x22, 0x22)
    with pytest.raises(NegativeResponse) as info:
        client.read_did(DID)
    assert info.value.sid == 0x22 and info.value.nrc == 0x22
    message = str(info.value)
    assert "conditions non remplies" in message and "0x22" in message


@pytest.mark.parametrize("nrc, fragment", [
    (0x11, "service non supporté"), (0x12, "sous-fonction"), (0x13, "longueur"),
    (0x31, "hors plage"), (0x7F, "session active"), (0x7E, "session active"),
    (0x92, "tension trop élevée"), (0x93, "tension trop basse"), (0x83, "moteur tourne"),
])
def test_known_nrc_are_translated(nrc, fragment):
    assert fragment in NegativeResponse(0x2E, nrc).args[0]
    assert fragment in NRC_FR[nrc]


def test_unknown_nrc_is_labelled_unknown():
    assert "inconnu" in str(NegativeResponse(0x2E, 0xAB)) and "0xAB" in str(NegativeResponse(0x2E, 0xAB))


@pytest.mark.parametrize("nrc", [0x33, 0x35, 0x36, 0x37])
def test_security_nrc_is_explained_and_never_bypassed(nrc):
    client, ecu, _ = make_client()
    ecu.fail_next(0x2E, nrc)
    with pytest.raises(NegativeResponse) as info:
        client.write_did(DID, b"\x01")
    assert "accès sécurisé" in str(info.value) and "contourné" in str(info.value)
    assert 0x27 not in ecu.received_sids()  # aucune tentative d'accès sécurisé
    assert len(ecu.received) == 1  # et pas de seconde tentative


def test_response_pending_0x78_stops_by_prudence():
    client, ecu, _ = make_client()
    ecu.fail_next(0x2E, 0x78)
    with pytest.raises(NegativeResponse, match="pas implémentée"):
        client.write_did(DID, b"\x01")


def test_unexpected_responses_are_errors():
    client, ecu, _ = make_client()
    ecu.params[bytes.fromhex("1235")] = b"\x05"
    original = ecu.handle
    ecu.handle = lambda p: bytes([0x62, 0x12, 0x35, 0x05]) if p[0] == 0x22 else original(p)
    with pytest.raises(UdsError, match="autre identifiant"):
        client.read_did(DID)
    ecu.handle = lambda p: bytes([0x41, 0x00])
    with pytest.raises(UdsError, match="inattendue"):
        client.read_did(DID)
    ecu.handle = lambda p: b""
    with pytest.raises(UdsError, match="vide"):
        client.read_did(DID)
    ecu.handle = lambda p: bytes([0x7F, 0x22])
    with pytest.raises(UdsError, match="incomplète"):
        client.read_did(DID)


# ---------------------------------------------------------------- dry-run


def test_dry_run_sends_no_write_and_no_clear():
    client, ecu, log = make_client(dry_run=True)
    assert client.write_did(DID, b"\x01") is False
    assert client.clear_dtcs(bytes.fromhex("FFFFFF")) is False
    assert ecu.received == []
    assert ecu.params[DID] == b"\x00" and ecu.dtcs
    text = "\n".join(e.text for e in log.entries if e.direction == "DRY")
    assert "NON ENVOYÉ" in text and "2E 12 34 01" in text and "14 FF FF FF" in text


def test_dry_run_still_sends_reads_and_session_control():
    client, ecu, _ = make_client(dry_run=True)
    client.session_control(0x03)
    client.tester_present()
    assert client.read_did(DID) == b"\x00"
    assert len(client.read_dtcs(0xFF)) == 2
    assert sorted(ecu.received_sids()) == [0x10, 0x19, 0x22, 0x3E]


def test_argument_validation():
    client, _, _ = make_client()
    with pytest.raises(UdsError):
        client.read_did(b"\x12")
    with pytest.raises(UdsError):
        client.write_did(DID, b"")
    with pytest.raises(UdsError):
        client.clear_dtcs(b"\xFF")
