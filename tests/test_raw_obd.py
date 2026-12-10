"""Requêtes brutes (mode 02 / 0A) : on teste la construction et le décodage, sans dongle."""

import obd
from obd.protocols import ECU
from obd.protocols.protocol import Frame, Message

from valise.connection import format_value, freeze_command, permanent_dtc_command


def message(*data: int) -> Message:
    msg = Message([Frame("raw")])
    msg.data = bytearray(data)
    msg.ecu = ECU.ENGINE
    return msg


def test_python_obd_mode02_lacks_the_frame_byte():
    # Raison d'être du code brut : python-obd envoie « 0202 » sans numéro de trame.
    assert obd.commands.DTC_FREEZE_DTC.command == b"0202"
    assert freeze_command("FREEZE_DTC").command == b"020200"
    assert freeze_command("RPM", frame=1).command == b"020C01"


def test_freeze_dtc_decoding():
    cmd = freeze_command("FREEZE_DTC")
    response = cmd([message(0x42, 0x02, 0x00, 0x04, 0x20)])
    assert response.value[0] == "P0420"


def test_freeze_dtc_zero_means_no_frame():
    response = freeze_command("FREEZE_DTC")([message(0x42, 0x02, 0x00, 0x00, 0x00)])
    assert response.value is None


def test_freeze_pid_decoding_reuses_mode01_decoder():
    # RPM = (A*256 + B) / 4 = 0x1AF8 / 4 = 1726
    response = freeze_command("RPM")([message(0x42, 0x0C, 0x00, 0x1A, 0xF8)])
    assert round(response.value.magnitude) == 1726
    # température liquide : A - 40 = 88 °C
    response = freeze_command("COOLANT_TEMP")([message(0x42, 0x05, 0x00, 128)])
    assert round(response.value.magnitude) == 88


def test_permanent_dtc_command_mode_0a():
    cmd = permanent_dtc_command()
    assert cmd.command == b"0A"
    response = cmd([message(0x4A, 0x01, 0x04, 0x20)])
    assert [code for code, _ in response.value] == ["P0420"]


def test_format_value():
    response = freeze_command("COOLANT_TEMP")([message(0x42, 0x05, 0x00, 128)])
    assert format_value(response.value).startswith("88")
    assert format_value(("Closed loop", "")) == "Closed loop"
    assert format_value(("", "")) == "-"
