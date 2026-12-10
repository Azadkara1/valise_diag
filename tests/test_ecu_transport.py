import pytest

from valise.ecu.sim_ecu import SimEcu, SimLink
from valise.ecu.transport import (
    Elm327Link,
    FrameLog,
    LinkConfig,
    TransportError,
    hex_bytes,
    parse_elm_response,
)

CONFIG = LinkConfig("CAN_11bit_500k", 0x7A0, 0x7A8)  # valeurs de test


# ---------------------------------------------------------------- analyse des réponses ELM


def test_parse_single_frame():
    assert parse_elm_response(["62 12 34 01"]) == bytes.fromhex("62123401")
    assert parse_elm_response(["62123401"]) == bytes.fromhex("62123401")
    assert parse_elm_response(["SEARCHING...", "62 12 34 01", ">"]) == bytes.fromhex("62123401")
    assert parse_elm_response(["7f 2e 22"]) == bytes.fromhex("7F2E22")


def test_parse_multi_frame():
    lines = ["00B", "0: 62 12 34 AA BB CC", "1: DD EE FF 00 00 00 00"]
    assert parse_elm_response(lines) == bytes.fromhex("621234AABBCCDDEEFF0000")  # tronqué à 0x00B = 11 octets
    assert parse_elm_response(["008", "0: 62 12 34 01 02 03", "1: 04 05"]) == bytes.fromhex("6212340102030405")


@pytest.mark.parametrize("line, fragment", [
    ("NO DATA", "aucune réponse"), ("CAN ERROR", "bus CAN"), ("BUS BUSY", "occupé"),
    ("BUFFER FULL", "saturé"), ("UNABLE TO CONNECT", "connecter"), ("?", "non comprise"),
    ("STOPPED", "interrompue"),
])
def test_parse_errors(line, fragment):
    with pytest.raises(TransportError, match=fragment):
        parse_elm_response([line])


@pytest.mark.parametrize("lines", [[], ["", ">"], ["ZZ 12"], ["621"], ["0: 62 ZZ"]])
def test_parse_garbage(lines):
    with pytest.raises(TransportError):
        parse_elm_response(lines)


# ---------------------------------------------------------------- journal


def test_frame_log_formats_timestamps_exports_and_notifies(tmp_path):
    log = FrameLog()
    seen = []
    log.subscribe(seen.append)
    log.tx("22 12 34")
    log.rx("62 12 34 01")
    log.info("étape")
    assert [e.direction for e in log.entries] == ["TX", "RX", "INFO"] and len(seen) == 3
    line = log.entries[0].format()
    assert line.startswith("[") and "TX" in line and "22 12 34" in line and line[3] == ":"
    path = log.export(tmp_path / "sous" / "journal.txt", header=["Recette : test"])
    text = path.read_text(encoding="utf-8")
    assert "Recette : test" in text and "62 12 34 01" in text and "étape" in text
    log.clear()
    assert log.entries == []


def test_hex_bytes():
    assert hex_bytes(bytes([0x2E, 0x0A, 0xFF])) == "2E 0A FF"


# ---------------------------------------------------------------- liaison simulée


def test_sim_link_checks_addresses_and_logs_frames():
    ecu = SimEcu(0x7A0, 0x7A8, params={b"\x12\x34": b"\x00"})
    log = FrameLog()
    link = SimLink(ecu, log)
    with pytest.raises(TransportError, match="liaison non ouverte"):
        link.exchange(b"\x22\x12\x34")
    link.open(CONFIG)
    assert link.exchange(b"\x22\x12\x34") == bytes.fromhex("62123400")
    texts = [e.text for e in log.entries]
    assert any("7A0" in t and "22 12 34" in t for t in texts) and any("7A8" in t and "62 12 34 00" in t for t in texts)

    wrong = SimLink(ecu, FrameLog())
    wrong.open(LinkConfig("CAN_11bit_500k", 0x7B0, 0x7B8))
    with pytest.raises(TransportError, match="NO DATA"):
        wrong.exchange(b"\x22\x12\x34")
    assert len(ecu.received) == 1  # le calculateur n'a rien reçu de la mauvaise adresse


# ---------------------------------------------------------------- ELM327 avec faux port série


class FakeSerial:
    """Faux port série : répond comme un ELM327 à partir d'un script commande -> texte."""

    def __init__(self, script, version="ELM327 v1.5"):
        self.script, self.version = script, version
        self.sent: list[str] = []
        self._rx = b""
        self.closed = False

    @property
    def in_waiting(self):
        return len(self._rx)

    def write(self, data: bytes):
        command = data.decode("ascii").strip()
        self.sent.append(command)
        if command == "ATZ":
            reply = self.version
        else:
            reply = self.script(command)
        self._rx += (reply + "\r\r>").encode("ascii")

    def read(self, n=1):
        chunk, self._rx = self._rx[:n], self._rx[n:]
        return chunk

    def close(self):
        self.closed = True


def make_link(script, **kw):
    holder = {}

    def factory(port, baud):
        holder["ser"] = FakeSerial(script, **kw)
        holder["baud"] = baud
        return holder["ser"]

    log = FrameLog()
    return Elm327Link(log, port="COM_TEST", serial_factory=factory, read_timeout=0.5), holder, log


def ok_script(extra=None):
    extra = extra or {}
    return lambda cmd: extra.get(cmd, "OK")


def test_elm_init_sequence_uses_recipe_values_only():
    link, holder, _ = make_link(ok_script())
    link.open(CONFIG)
    assert holder["ser"].sent == [
        "ATZ", "ATE0", "ATL0", "ATH0", "ATSP6", "ATSH7A0", "ATCRA7A8", "ATCAF1",
        "ATFCSH7A0", "ATFCSD300000", "ATFCSM1",
    ]
    link.close()
    assert holder["ser"].sent[-1] == "ATD" and holder["ser"].closed


def test_elm_protocol_number_follows_the_recipe():
    link, holder, _ = make_link(ok_script())
    link.open(LinkConfig("CAN_11bit_250k", 0x123, 0x456))
    assert "ATSP8" in holder["ser"].sent and "ATSH123" in holder["ser"].sent and "ATCRA456" in holder["ser"].sent


def test_elm_unsupported_protocol_is_refused_before_any_traffic():
    link, holder, _ = make_link(ok_script())
    with pytest.raises(TransportError, match="protocole non pris en charge"):
        link.open(LinkConfig("CAN_29bit_500k", 0x7A0, 0x7A8))
    assert holder == {}


def test_elm_exchange_single_and_multi_frame():
    replies = {"221234": "62 12 34 01", "221235": "00A\r0: 62 12 35 01 02 03\r1: 04 05 06 07"}
    link, holder, log = make_link(ok_script(replies))
    link.open(CONFIG)
    assert link.exchange(bytes.fromhex("221234")) == bytes.fromhex("62123401")
    assert link.exchange(bytes.fromhex("221235")) == bytes.fromhex("62123501020304050607")
    assert holder["ser"].sent[-1] == "221235"
    directions = [e.direction for e in log.entries]
    assert "TX" in directions and "RX" in directions and "ELM>" in directions and "ELM<" in directions
    assert any(e.direction == "TX" and e.text == "22 12 34" for e in log.entries)
    assert any(e.direction == "RX" and e.text == "62 12 34 01" for e in log.entries)


def test_elm_request_longer_than_7_bytes_is_refused_without_sending():
    link, holder, _ = make_link(ok_script())
    link.open(CONFIG)
    sent_before = list(holder["ser"].sent)
    with pytest.raises(TransportError, match="7 octets"):
        link.exchange(bytes(8))
    assert holder["ser"].sent == sent_before
    # 7 octets restent acceptés
    link2, _, _ = make_link(ok_script({"2E123400000000": "6E 12 34"}))
    link2.open(CONFIG)
    assert link2.exchange(bytes.fromhex("2E123400000000")) == bytes.fromhex("6E1234")


def test_elm_no_data_and_errors_are_transport_errors():
    link, _, log = make_link(ok_script({"221234": "NO DATA"}))
    link.open(CONFIG)
    with pytest.raises(TransportError, match="NO DATA"):
        link.exchange(bytes.fromhex("221234"))
    assert any(e.direction == "ERR" for e in log.entries)


def test_elm_refused_at_command_stops_initialisation():
    link, _, _ = make_link(ok_script({"ATCRA7A8": "?"}))
    with pytest.raises(TransportError, match="ATCRA7A8"):
        link.open(CONFIG)


def test_elm_not_an_elm_327():
    link, _, _ = make_link(ok_script(), version="HELLO")
    with pytest.raises(TransportError, match="ne répond pas comme un ELM327"):
        link.open(CONFIG)


def test_elm_unopenable_port():
    def factory(port, baud):
        raise OSError("accès refusé")

    link = Elm327Link(FrameLog(), port="COM9", serial_factory=factory)
    with pytest.raises(TransportError, match="impossible d'ouvrir le port COM9"):
        link.open(CONFIG)


def test_elm_exchange_before_open():
    link = Elm327Link(FrameLog(), port="COM9", serial_factory=lambda p, b: None)
    with pytest.raises(TransportError, match="non ouverte"):
        link.exchange(b"\x22\x12\x34")


def test_elm_no_adapter_without_port(monkeypatch):
    from valise import ports
    from valise.connection import NoAdapterError

    monkeypatch.setattr(ports.list_ports, "comports", lambda: [])
    link = Elm327Link(FrameLog(), serial_factory=lambda p, b: None)
    with pytest.raises(NoAdapterError, match="aucun adaptateur détecté"):
        link.open(CONFIG)
