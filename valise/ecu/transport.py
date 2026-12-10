"""Transport ISO-TP : requêtes brutes via un ELM327, et journal horodaté des trames.

Aucune adresse ni aucune valeur de calculateur ici : tout vient d'un `LinkConfig` construit
à partir d'une recette.

LIMITES CONNUES (à valider avec le vrai dongle) :
  * l'ELM327 ne sait ENVOYER que des trames simples (7 octets de données au plus) : une écriture
    dont la requête dépasse 7 octets est refusée ; il sait en revanche RECEVOIR des réponses multi-trames ;
  * seuls les protocoles CAN 11 bits sont pris en charge ;
  * le format de sortie multi-trames de l'ELM327 (ligne de longueur puis lignes « 0: », « 1: »)
    est géré d'après sa documentation, sans avoir été essayé sur un vrai adaptateur.
"""

from __future__ import annotations

import re
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable


class TransportError(Exception):
    """Erreur de liaison avec l'adaptateur ou absence de réponse (message lisible)."""


# Protocole de la recette -> numéro de protocole ELM327 (commande ATSP). CAN 11 bits uniquement.
PROTOCOLS = {
    "CAN_11bit_500k": "6",
    "CAN_11bit_250k": "8",
}

ELM_MAX_REQUEST_BYTES = 7


@dataclass(frozen=True)
class LinkConfig:
    protocol: str  # clé de PROTOCOLS
    request_id: int  # identifiant CAN 11 bits des requêtes (testeur -> calculateur)
    response_id: int  # identifiant CAN 11 bits des réponses (calculateur -> testeur)


# --------------------------------------------------------------------------
# Journal des trames
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LogEntry:
    ts: datetime
    direction: str  # TX | RX | INFO | DRY | ERR | ELM>  | ELM<
    text: str

    def format(self) -> str:
        return f"[{self.ts.strftime('%H:%M:%S.%f')[:-3]}] {self.direction:<4} {self.text}"


class FrameLog:
    """Journal horodaté (thread-safe) des trames envoyées / reçues et des étapes du flux."""

    def __init__(self) -> None:
        self._entries: list[LogEntry] = []
        self._lock = threading.Lock()
        self._subscribers: list[Callable[[LogEntry], None]] = []

    def add(self, direction: str, text: str) -> LogEntry:
        entry = LogEntry(datetime.now(), direction, text)
        with self._lock:
            self._entries.append(entry)
            subscribers = list(self._subscribers)
        for callback in subscribers:
            callback(entry)
        return entry

    def info(self, text: str) -> None:
        self.add("INFO", text)

    def tx(self, text: str) -> None:
        self.add("TX", text)

    def rx(self, text: str) -> None:
        self.add("RX", text)

    @property
    def entries(self) -> list[LogEntry]:
        with self._lock:
            return list(self._entries)

    def subscribe(self, callback: Callable[[LogEntry], None]) -> None:
        with self._lock:
            self._subscribers.append(callback)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def as_text(self, header: list[str] | None = None) -> str:
        lines = [*(header or []), *(e.format() for e in self.entries)]
        return "\n".join(lines) + "\n"

    def export(self, path: Path | str, header: list[str] | None = None) -> Path:
        """Écrit le journal en .txt (UTF-8) pour analyse."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        head = [
            "Valise OBD-II - journal des trames (module constructeur)",
            f"Exporté le {datetime.now().astimezone().isoformat(timespec='seconds')}",
            *(header or []),
            "",
        ]
        path.write_text(self.as_text(head), encoding="utf-8")
        return path


def hex_bytes(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


# --------------------------------------------------------------------------
# Interface de liaison
# --------------------------------------------------------------------------


class IsoTpLink(ABC):
    """Une liaison ISO-TP vers UN calculateur : on envoie une requête UDS, on reçoit la réponse."""

    @abstractmethod
    def open(self, config: LinkConfig) -> None: ...

    @abstractmethod
    def exchange(self, payload: bytes) -> bytes:
        """Envoie `payload` (requête UDS) et renvoie la réponse (octets UDS, sans en-tête ISO-TP)."""

    @abstractmethod
    def close(self) -> None: ...


# --------------------------------------------------------------------------
# ELM327
# --------------------------------------------------------------------------

_ERROR_MESSAGES = {
    "NO DATA": "aucune réponse du calculateur (NO DATA) : vérifiez les adresses, le contact et le branchement",
    "CAN ERROR": "erreur sur le bus CAN (CAN ERROR)",
    "BUS BUSY": "bus occupé (BUS BUSY)",
    "BUS ERROR": "erreur de bus (BUS ERROR)",
    "FB ERROR": "erreur de bus (FB ERROR)",
    "DATA ERROR": "données reçues illisibles (DATA ERROR)",
    "BUFFER FULL": "tampon de l'adaptateur saturé (BUFFER FULL)",
    "STOPPED": "requête interrompue (STOPPED)",
    "UNABLE TO CONNECT": "impossible de se connecter au bus (UNABLE TO CONNECT)",
    "ERROR": "erreur signalée par l'adaptateur",
}
_HEX_RE = re.compile(r"^[0-9A-F]+$")
_MULTI_RE = re.compile(r"^([0-9A-F]):\s*(.*)$")
_LEN_RE = re.compile(r"^[0-9A-F]{3}$")


def parse_elm_response(lines: list[str]) -> bytes:
    """Convertit la sortie texte de l'ELM327 (ATH0, ATCAF1) en octets de réponse UDS.

    Trame simple : « 62 12 34 01 ».
    Multi-trames : une ligne de longueur (« 00B »), puis « 0: 62 12 ... », « 1: ... ».
    """
    cleaned = []
    for raw in lines:
        line = raw.strip().upper()
        if not line or line.startswith("SEARCHING") or line == ">":
            continue
        cleaned.append(line)
    for line in cleaned:
        for token, message in _ERROR_MESSAGES.items():
            if token in line:
                raise TransportError(message)
        if line == "?":
            raise TransportError("commande non comprise par l'adaptateur (?)")
    if not cleaned:
        raise TransportError("réponse vide de l'adaptateur")

    if any(_MULTI_RE.match(line) for line in cleaned):
        total = None
        data = bytearray()
        for line in cleaned:
            multi = _MULTI_RE.match(line)
            if multi:
                data += _parse_hex(multi.group(2))
            elif _LEN_RE.match(line):
                total = int(line, 16)
            else:
                raise TransportError(f"réponse multi-trames illisible : {line!r}")
        return bytes(data[:total] if total is not None else data)

    # Trame simple : on prend la première ligne (le filtre ATCRA ne laisse passer qu'un calculateur).
    return _parse_hex(cleaned[0])


def _parse_hex(text: str) -> bytes:
    compact = text.replace(" ", "")
    if not compact or len(compact) % 2 or not _HEX_RE.match(compact):
        raise TransportError(f"réponse illisible : {text!r}")
    return bytes.fromhex(compact)


class Elm327Link(IsoTpLink):
    """ELM327 pilotée directement par pyserial (AT SH / CRA / CAF / FC...).

    Cette liaison ouvre le port elle-même : la connexion OBD standard (python-obd) doit être fermée.
    `serial_factory(port, baudrate)` permet d'injecter un faux port dans les tests.
    """

    BAUDRATES = (38400, 115200, 9600)

    def __init__(self, log: FrameLog, port: str | None = None,
                 serial_factory: Callable | None = None, read_timeout: float = 4.0) -> None:
        self._log = log
        self._port = port
        self._factory = serial_factory
        self._timeout = read_timeout
        self._ser = None

    # -- ouverture ---------------------------------------------------------

    def open(self, config: LinkConfig) -> None:
        if config.protocol not in PROTOCOLS:
            raise TransportError(f"protocole non pris en charge : {config.protocol}")
        self._ser = self._open_serial()
        self._init_elm(config)

    def _resolve_port(self) -> str:
        if self._port:
            return self._port
        from ..connection import NoAdapterError, _no_adapter_message
        from .. import ports

        adapters = ports.find_adapters()
        if not adapters:
            raise NoAdapterError(_no_adapter_message())
        return adapters[0].device

    def _open_serial(self):
        port = self._resolve_port()
        factory = self._factory
        if factory is None:
            import serial

            factory = lambda p, b: serial.Serial(p, b, timeout=0.1)  # noqa: E731
        last = "aucune réponse"
        for baud in self.BAUDRATES:
            try:
                ser = factory(port, baud)
            except Exception as exc:
                raise TransportError(f"impossible d'ouvrir le port {port} : {exc}") from exc
            self._ser = ser
            self._log.info(f"Port {port} ouvert à {baud} bauds")
            try:
                lines = self._command("ATZ", timeout=3.0)
            except TransportError as exc:
                lines, last = [], str(exc)
            if any("ELM" in line.upper() for line in lines):
                return ser
            ser.close()
            self._ser = None
        raise TransportError(f"l'adaptateur sur {port} ne répond pas comme un ELM327 ({last}).")

    def _init_elm(self, config: LinkConfig) -> None:
        steps = [
            "ATE0", "ATL0", "ATH0",
            f"ATSP{PROTOCOLS[config.protocol]}",
            f"ATSH{config.request_id:03X}",
            f"ATCRA{config.response_id:03X}",
            "ATCAF1",
            # Contrôle de flux explicite (ISO 15765-2) : trame « 30 00 00 » (continuer, BS=0, STmin=0).
            f"ATFCSH{config.request_id:03X}",
            "ATFCSD300000",
            "ATFCSM1",
        ]
        for command in steps:
            lines = self._command(command)
            if not any(line.strip().upper() == "OK" for line in lines):
                raise TransportError(f"l'adaptateur a refusé « {command} » : {' '.join(lines) or 'pas de réponse'}")

    # -- échanges ------------------------------------------------------------

    def exchange(self, payload: bytes) -> bytes:
        if len(payload) > ELM_MAX_REQUEST_BYTES:
            raise TransportError(
                f"requête de {len(payload)} octets : l'ELM327 n'envoie que des trames simples "
                f"({ELM_MAX_REQUEST_BYTES} octets au plus)."
            )
        self._log.tx(hex_bytes(payload))
        lines = self._command(payload.hex().upper(), timeout=self._timeout)
        try:
            response = parse_elm_response(lines)
        except TransportError as exc:
            self._log.add("ERR", str(exc))
            raise
        self._log.rx(hex_bytes(response))
        return response

    def _command(self, text: str, timeout: float = 2.0) -> list[str]:
        if self._ser is None:
            raise TransportError("liaison non ouverte")
        self._log.add("ELM>", text)
        try:
            self._ser.write((text + "\r").encode("ascii"))
            raw = self._read_until_prompt(timeout)
        except OSError as exc:
            raise TransportError(f"erreur de communication série : {exc}") from exc
        lines = [ln.strip() for ln in re.split(r"[\r\n]+", raw) if ln.strip()]
        lines = [ln for ln in lines if ln.upper() != text.upper()]  # écho éventuel
        for line in lines:
            self._log.add("ELM<", line)
        return lines

    def _read_until_prompt(self, timeout: float) -> str:
        deadline = time.monotonic() + timeout
        buffer = b""
        while time.monotonic() < deadline:
            chunk = self._ser.read(getattr(self._ser, "in_waiting", 0) or 1)
            if chunk:
                buffer += chunk
                if b">" in buffer:
                    break
            else:
                time.sleep(0.005)
        text = buffer.decode("ascii", errors="ignore").replace(">", "")
        if not text.strip() and not buffer:
            raise TransportError("pas de réponse de l'adaptateur (délai dépassé)")
        return text

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._command("ATD", timeout=1.0)  # remet l'adaptateur à ses valeurs par défaut
            except TransportError:
                pass
            try:
                self._ser.close()
            finally:
                self._ser = None
