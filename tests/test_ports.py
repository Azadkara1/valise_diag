from types import SimpleNamespace

import pytest

from valise import ports
from valise.connection import NoAdapterError, ObdBackend


def fake(device, description, vid=None, pid=None):
    return SimpleNamespace(device=device, description=description, vid=vid, pid=pid)


def test_ch340_is_flagged_and_listed_first(monkeypatch):
    monkeypatch.setattr(
        ports.list_ports,
        "comports",
        lambda: [fake("COM3", "Bluetooth"), fake("COM7", "USB-SERIAL CH340", 0x1A86, 0x7523)],
    )
    listed = ports.list_serial_ports()
    assert [p.device for p in listed] == ["COM7", "COM3"]
    assert listed[0].is_ch340 and not listed[1].is_ch340
    assert listed[0].vid_pid == "1A86:7523"
    assert [p.device for p in ports.find_adapters()] == ["COM7"]


def test_no_adapter_message_mentions_other_ports(monkeypatch):
    monkeypatch.setattr(ports.list_ports, "comports", lambda: [fake("COM3", "Bluetooth")])
    with pytest.raises(NoAdapterError) as info:
        ObdBackend().connect()
    text = str(info.value)
    assert "aucun adaptateur détecté" in text
    assert "COM3" in text and "--port" in text and "--sim" in text


def test_no_port_at_all(monkeypatch):
    monkeypatch.setattr(ports.list_ports, "comports", lambda: [])
    with pytest.raises(NoAdapterError, match="aucun adaptateur détecté"):
        ObdBackend().connect()
