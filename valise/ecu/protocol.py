"""Services UDS (ISO 14229-1) : 0x10, 0x14, 0x19, 0x22, 0x2E, 0x3E. Rien d'autre.

Les formats de messages et les codes de réponse négative (NRC) ci-dessous sont ceux de la norme ;
aucune valeur propre à un véhicule n'apparaît ici (adresses, identifiants, octets viennent des recettes).
KWP2000 n'est PAS implémenté.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import safety
from .transport import FrameLog, IsoTpLink, hex_bytes

# Codes de réponse négative (ISO 14229-1), en français.
NRC_FR = {
    0x10: "refus général (generalReject)",
    0x11: "service non supporté par ce calculateur",
    0x12: "sous-fonction non supportée",
    0x13: "longueur du message incorrecte ou format invalide",
    0x14: "réponse trop longue",
    0x21: "calculateur occupé, réessayez plus tard",
    0x22: "conditions non remplies (contact, moteur, vitesse, tension... à vérifier)",
    0x24: "erreur dans l'enchaînement des requêtes",
    0x25: "pas de réponse d'un sous-composant",
    0x26: "un défaut empêche l'exécution de l'action demandée",
    0x31: "valeur ou identifiant hors plage (requestOutOfRange)",
    0x33: "accès refusé : accès sécurisé requis",
    0x35: "clé d'accès invalide",
    0x36: "nombre de tentatives d'accès dépassé",
    0x37: "délai d'attente avant nouvelle tentative non écoulé",
    0x70: "transfert refusé",
    0x71: "transfert suspendu",
    0x72: "échec général de programmation",
    0x73: "mauvais compteur de bloc",
    0x78: "réponse en attente (le calculateur demande d'attendre)",
    0x7E: "sous-fonction non supportée dans la session active",
    0x7F: "service non supporté dans la session active",
    0x81: "régime moteur trop élevé",
    0x82: "régime moteur trop bas",
    0x83: "le moteur tourne",
    0x84: "le moteur est arrêté",
    0x85: "durée de fonctionnement du moteur insuffisante",
    0x86: "température trop élevée",
    0x87: "température trop basse",
    0x88: "vitesse du véhicule trop élevée",
    0x89: "vitesse du véhicule trop basse",
    0x8A: "position de pédale / papillon trop élevée",
    0x8B: "position de pédale / papillon trop basse",
    0x8C: "boîte de vitesses pas au point mort",
    0x8D: "boîte de vitesses pas en prise",
    0x8F: "contacteur de frein non fermé",
    0x90: "levier de vitesses pas sur Park",
    0x91: "embrayage du convertisseur verrouillé",
    0x92: "tension trop élevée",
    0x93: "tension trop basse",
}

_SECURITY_NRCS = {0x33, 0x35, 0x36, 0x37}

# Bits de l'octet d'état d'un DTC (ISO 14229-1, statusOfDTC), du bit 0 au bit 7.
DTC_STATUS_BITS = (
    "défaut présent (testFailed)",
    "défaut présent pendant le cycle en cours",
    "défaut en attente (pending)",
    "défaut confirmé",
    "test non terminé depuis l'effacement",
    "défaut présent depuis l'effacement",
    "test non terminé pendant le cycle en cours",
    "voyant demandé (warningIndicatorRequested)",
)


class UdsError(Exception):
    """Erreur de protocole (réponse inattendue, etc.)."""


class NegativeResponse(UdsError):
    """Réponse négative du calculateur : le flux s'arrête, le motif est affiché en clair."""

    def __init__(self, sid: int, nrc: int) -> None:
        self.sid, self.nrc = sid, nrc
        reason = NRC_FR.get(nrc, "code de réponse négative inconnu")
        message = f"Le calculateur refuse la requête (service 0x{sid:02X}) : {reason} [NRC 0x{nrc:02X}]."
        if nrc == 0x78:
            message += (" La gestion de « réponse en attente » n'est pas implémentée : "
                        "l'opération est arrêtée par prudence.")
        if nrc in _SECURITY_NRCS:
            message += " " + safety.SECURITY_REFUSAL
        super().__init__(message)


@dataclass(frozen=True)
class DtcRecord:
    dtc: bytes  # 3 octets, tels que renvoyés par le calculateur
    status: int

    @property
    def dtc_hex(self) -> str:
        return self.dtc.hex().upper()

    @property
    def status_flags(self) -> list[str]:
        return [label for bit, label in enumerate(DTC_STATUS_BITS) if self.status & (1 << bit)]

    @property
    def indicative_code(self) -> str:
        """Forme « P0420 » des deux premiers octets, à titre INDICATIF (le format réel dépend du constructeur)."""
        high, low = self.dtc[0], self.dtc[1]
        system = "PCBU"[high >> 6]
        return f"{system}{(high >> 4) & 0x3}{high & 0x0F:X}{low:02X}"

    def describe(self) -> str:
        flags = ", ".join(self.status_flags) or "aucun indicateur actif"
        return f"{self.dtc_hex} (indicatif {self.indicative_code}) - état {self.status:02X} : {flags}"


class UdsClient:
    """Émet les requêtes UDS autorisées sur une liaison ISO-TP.

    Toute requête passe par `request()` : liste blanche de services, dry-run, décodage des NRC.
    """

    def __init__(self, link: IsoTpLink, log: FrameLog, dry_run: bool = True) -> None:
        self.link = link
        self.log = log
        self.dry_run = dry_run

    def request(self, payload: bytes) -> bytes | None:
        """Envoie une requête et renvoie la réponse POSITIVE.

        Renvoie None si la requête est une écriture et que le dry-run est actif (rien n'est envoyé).
        Lève SafetyViolation (service interdit), NegativeResponse (NRC), UdsError (réponse incohérente).
        """
        safety.check_request(payload)
        sid = payload[0]
        if self.dry_run and sid in safety.WRITE_SERVICES:
            self.log.add("DRY", f"NON ENVOYÉ (essai à blanc) : {hex_bytes(payload)}")
            return None
        response = self.link.exchange(payload)
        if not response:
            raise UdsError("réponse vide du calculateur")
        if response[0] == 0x7F:
            if len(response) < 3:
                raise UdsError(f"réponse négative incomplète : {hex_bytes(response)}")
            raise NegativeResponse(response[1], response[2])
        if response[0] != sid + 0x40:
            raise UdsError(
                f"réponse inattendue : {hex_bytes(response)} (attendu 0x{sid + 0x40:02X} après le service 0x{sid:02X})"
            )
        return response

    # -- 0x10 -------------------------------------------------------------

    def session_control(self, subfunction: int) -> None:
        response = self.request(bytes([safety.SID_SESSION_CONTROL, subfunction]))
        if response is not None and (len(response) < 2 or response[1] != subfunction):
            raise UdsError(f"réponse de session inattendue : {hex_bytes(response)}")

    # -- 0x3E -------------------------------------------------------------

    def tester_present(self) -> None:
        response = self.request(bytes([safety.SID_TESTER_PRESENT, 0x00]))
        if response is not None and (len(response) < 2 or response[1] != 0x00):
            raise UdsError(f"réponse TesterPresent inattendue : {hex_bytes(response)}")

    # -- 0x19 (sous-fonction 0x02 : reportDTCByStatusMask) -------------------

    def read_dtcs(self, status_mask: int) -> list[DtcRecord]:
        response = self.request(bytes([safety.SID_READ_DTC, 0x02, status_mask]))
        assert response is not None  # lecture : jamais bloquée par le dry-run
        if len(response) < 3 or response[1] != 0x02:
            raise UdsError(f"réponse 0x19 inattendue : {hex_bytes(response)}")
        body = response[3:]  # 59 02 <masque de disponibilité> puis enregistrements de 4 octets
        if len(body) % 4:
            raise UdsError(f"liste de DTC de longueur incorrecte : {hex_bytes(response)}")
        return [DtcRecord(bytes(body[i:i + 3]), body[i + 3]) for i in range(0, len(body), 4)]

    # -- 0x14 -------------------------------------------------------------

    def clear_dtcs(self, group: bytes) -> bool:
        """Efface les DTC du groupe. Renvoie False si rien n'a été envoyé (dry-run)."""
        if len(group) != 3:
            raise UdsError("le groupe de DTC doit faire 3 octets")
        response = self.request(bytes([safety.SID_CLEAR_DTC, *group]))
        return response is not None

    # -- 0x22 -------------------------------------------------------------

    def read_did(self, did: bytes) -> bytes:
        if len(did) != 2:
            raise UdsError("l'identifiant (DID) doit faire 2 octets")
        response = self.request(bytes([safety.SID_READ_DID, *did]))
        assert response is not None
        if len(response) < 3 or response[1:3] != did:
            raise UdsError(f"réponse 0x22 pour un autre identifiant : {hex_bytes(response)}")
        return bytes(response[3:])

    # -- 0x2E -------------------------------------------------------------

    def write_did(self, did: bytes, value: bytes) -> bool:
        """Écrit UN identifiant. Renvoie False si rien n'a été envoyé (dry-run)."""
        if len(did) != 2:
            raise UdsError("l'identifiant (DID) doit faire 2 octets")
        if not value:
            raise UdsError("valeur à écrire vide")
        response = self.request(bytes([safety.SID_WRITE_DID, *did, *value]))
        if response is None:
            return False
        if response[1:3] != did:
            raise UdsError(f"réponse 0x2E pour un autre identifiant : {hex_bytes(response)}")
        return True
