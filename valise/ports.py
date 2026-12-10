"""Détection des ports COM (adaptateurs ELM327 USB, puce CH340 = VID 1A86)."""

from __future__ import annotations

from dataclasses import dataclass

from serial.tools import list_ports

CH340_VID = 0x1A86  # QinHeng Electronics : CH340 / CH341


@dataclass(frozen=True)
class PortInfo:
    device: str
    description: str
    vid: int | None
    pid: int | None

    @property
    def is_ch340(self) -> bool:
        return self.vid == CH340_VID

    @property
    def vid_pid(self) -> str:
        if self.vid is None:
            return "-"
        pid = f":{self.pid:04X}" if self.pid is not None else ""
        return f"{self.vid:04X}{pid}"


def list_serial_ports() -> list[PortInfo]:
    """Tous les ports série du système, CH340 en premier."""
    ports = [
        PortInfo(p.device, p.description or "", p.vid, p.pid)
        for p in list_ports.comports()
    ]
    return sorted(ports, key=lambda p: (not p.is_ch340, p.device))


def find_adapters() -> list[PortInfo]:
    """Adaptateurs reconnus automatiquement : ports CH340 uniquement.

    Les autres ports (Bluetooth, modems, etc.) ne sont jamais ouverts sans
    que l'utilisateur les désigne avec --port.
    """
    return [p for p in list_serial_ports() if p.is_ch340]
