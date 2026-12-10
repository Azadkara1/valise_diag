"""Faux calculateur UDS pour les tests et la simulation (aucun matériel).

Toutes les valeurs d'ici (identifiants, octets, DTC) sont des valeurs de SIMULATION, sans rapport avec
un véhicule réel. Le faux calculateur n'implémente que les services autorisés ; tout autre service
(dont 0x27) reçoit un refus « service non supporté » et reste visible dans `received`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .recipe import Recipe
from .transport import FrameLog, IsoTpLink, LinkConfig, TransportError, hex_bytes

# Valeurs de simulation uniquement.
SIM_DTCS = [(bytes.fromhex("000001"), 0x2F), (bytes.fromhex("000002"), 0x08)]


@dataclass
class SimEcu:
    request_id: int
    response_id: int
    params: dict[bytes, bytes] = field(default_factory=dict)  # DID -> valeur
    dtcs: list[tuple[bytes, int]] = field(default_factory=list)  # (DTC sur 3 octets, état)
    write_needs_extended: bool = False  # l'écriture exige la session étendue
    session: int = 0x01
    received: list[bytes] = field(default_factory=list)  # toutes les requêtes reçues
    nrc_once: dict[int, int] = field(default_factory=dict)  # service -> NRC, une seule fois
    nrc_always: dict[int, int] = field(default_factory=dict)  # service -> NRC, à chaque fois

    # -- simulation d'un refus --------------------------------------------------

    def fail_next(self, sid: int, nrc: int) -> None:
        """Le prochain `sid` reçu sera refusé avec ce NRC."""
        self.nrc_once[sid] = nrc

    def fail_always(self, sid: int, nrc: int) -> None:
        self.nrc_always[sid] = nrc

    # -- outils de test -----------------------------------------------------------

    def received_sids(self) -> list[int]:
        return [r[0] for r in self.received]

    def received_with(self, sid: int) -> list[bytes]:
        return [r for r in self.received if r[0] == sid]

    @classmethod
    def from_recipe(cls, recipe: Recipe) -> "SimEcu":
        """Un faux calculateur qui correspond à la recette (mêmes adresses, même identifiant)."""
        ecu = cls(recipe.request_id, recipe.response_id,
                  write_needs_extended=recipe.session_diagnostic == "etendue")
        if recipe.did is not None:
            if recipe.new_value is not None:
                # valeur initiale volontairement différente de la valeur cible
                ecu.params[recipe.did] = bytes(b ^ 0x01 for b in recipe.new_value)
            else:
                ecu.params[recipe.did] = b"\x00"
        if recipe.action in ("lire_dtc", "effacer_dtc"):
            ecu.dtcs = list(SIM_DTCS)
        return ecu

    # -- traitement d'une requête -------------------------------------------------

    def handle(self, payload: bytes) -> bytes:
        self.received.append(bytes(payload))
        if not payload:
            return self._nrc(0x00, 0x13)
        sid = payload[0]
        forced = self.nrc_once.pop(sid, None)
        if forced is None:
            forced = self.nrc_always.get(sid)
        if forced is not None:
            return self._nrc(sid, forced)

        if sid == 0x10:
            return self._session(payload)
        if sid == 0x3E:
            return bytes([0x7E, 0x00]) if payload[1:] == b"\x00" else self._nrc(sid, 0x12)
        if sid == 0x19:
            return self._read_dtc(payload)
        if sid == 0x14:
            return self._clear(payload)
        if sid == 0x22:
            return self._read_did(payload)
        if sid == 0x2E:
            return self._write_did(payload)
        return self._nrc(sid, 0x11)  # tout le reste : service non supporté

    @staticmethod
    def _nrc(sid: int, nrc: int) -> bytes:
        return bytes([0x7F, sid, nrc])

    def _session(self, p: bytes) -> bytes:
        if len(p) != 2:
            return self._nrc(0x10, 0x13)
        if p[1] not in (0x01, 0x03):
            return self._nrc(0x10, 0x12)
        self.session = p[1]
        return bytes([0x50, p[1], 0x00, 0x32, 0x01, 0xF4])

    def _read_dtc(self, p: bytes) -> bytes:
        if len(p) != 3:
            return self._nrc(0x19, 0x13)
        if p[1] != 0x02:
            return self._nrc(0x19, 0x12)
        out = bytearray([0x59, 0x02, 0xFF])
        for dtc, status in self.dtcs:
            if status & p[2]:  # un DTC est renvoyé si son état recoupe le masque
                out += dtc + bytes([status])
        return bytes(out)

    def _clear(self, p: bytes) -> bytes:
        if len(p) != 4:
            return self._nrc(0x14, 0x13)
        self.dtcs = []
        return bytes([0x54])

    def _read_did(self, p: bytes) -> bytes:
        if len(p) != 3:
            return self._nrc(0x22, 0x13)
        did = bytes(p[1:3])
        if did not in self.params:
            return self._nrc(0x22, 0x31)
        return bytes([0x62]) + did + self.params[did]

    def _write_did(self, p: bytes) -> bytes:
        if len(p) < 4:
            return self._nrc(0x2E, 0x13)
        did, value = bytes(p[1:3]), bytes(p[3:])
        if self.write_needs_extended and self.session != 0x03:
            return self._nrc(0x2E, 0x7F)
        if did not in self.params:
            return self._nrc(0x2E, 0x31)
        if len(value) != len(self.params[did]):
            return self._nrc(0x2E, 0x13)
        self.params[did] = value
        return bytes([0x6E]) + did


class SimLink(IsoTpLink):
    """Liaison ISO-TP factice vers un SimEcu (journalise comme la vraie liaison)."""

    def __init__(self, ecu: SimEcu, log: FrameLog) -> None:
        self.ecu = ecu
        self._log = log
        self._config: LinkConfig | None = None

    def open(self, config: LinkConfig) -> None:
        self._config = config
        self._log.info(
            f"Liaison SIMULÉE ouverte (requêtes {config.request_id:03X}, réponses {config.response_id:03X}, "
            f"{config.protocol})")

    def exchange(self, payload: bytes) -> bytes:
        if self._config is None:
            raise TransportError("liaison non ouverte")
        self._log.tx(f"{self._config.request_id:03X}  {hex_bytes(payload)}")
        if self._config.request_id != self.ecu.request_id or self._config.response_id != self.ecu.response_id:
            self._log.add("ERR", "NO DATA (adresses différentes de celles du calculateur simulé)")
            raise TransportError("aucune réponse du calculateur (NO DATA) : vérifiez les adresses")
        response = self.ecu.handle(payload)
        self._log.rx(f"{self._config.response_id:03X}  {hex_bytes(response)}")
        return response

    def close(self) -> None:
        if self._config is not None:
            self._log.info("Liaison SIMULÉE fermée")
        self._config = None
