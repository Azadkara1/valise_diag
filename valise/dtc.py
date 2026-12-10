"""DTC : libellés FR, lecture (scan), freeze frames, effacement.

Règle de libellé :
  * code constructeur (P1xxx, ...)  -> « code constructeur, libellé inconnu »,
    quelle que soit la table consultée (aucune invention) ;
  * code générique avec traduction dans data/dtc_fr.json -> libellé FR ;
  * code générique sans traduction mais présent dans la table python-obd
    -> libellé EN + « (non traduit) » ;
  * sinon -> « libellé inconnu ».
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import DATA_DIR
from .connection import Backend, DtcReadout, FreezeFrame
from .db import Database

LABEL_MANUFACTURER = "code constructeur, libellé inconnu"
LABEL_UNKNOWN = "libellé inconnu"
UNTRANSLATED_SUFFIX = "(non traduit)"

CLEAR_WARNING = (
    "L'effacement remet les readiness monitors à zéro : contrôle technique impossible "
    "pendant 50-100 km. Les codes permanents ne s'effacent pas."
)
CLEAR_CONFIRM_WORD = "EFFACER"

KINDS = ("stored", "pending", "permanent")
KIND_LABELS_FR = {
    "stored": "Codes stockés (mode 03)",
    "pending": "Codes en attente (mode 07)",
    "permanent": "Codes permanents (mode 0A)",
}


# -- libellés ---------------------------------------------------------------


def is_manufacturer_code(code: str) -> bool:
    """True si le code est défini par le constructeur (pas de libellé normalisé).

    Norme SAE J2012 / ISO 15031-6 : 2e caractère 1 (P1xxx, B1xxx, C1xxx, U1xxx),
    B2/C2/U2 (constructeur), P30xx-P33xx. Les plages réservées (B3, C3, U3)
    sont traitées comme non normalisées par prudence.
    """
    code = code.upper()
    system, second = code[0], code[1]
    if system == "P":
        return second == "1" or code[1:3] in ("30", "31", "32", "33")
    # B, C, U : seul le groupe 0 est normalisé
    return second != "0"


@lru_cache(maxsize=4)
def _load_fr(path: str) -> dict[str, str]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {k.upper(): v for k, v in data.items() if not k.startswith("_")}


def load_fr_labels(path: Path | None = None) -> dict[str, str]:
    return _load_fr(str(path or DATA_DIR / "dtc_fr.json"))


def _english_label(code: str) -> str | None:
    from obd.codes import DTC  # table anglaise de python-obd

    return DTC.get(code.upper()) or None


def describe(code: str, fr_labels: dict[str, str] | None = None) -> str:
    """Libellé à afficher pour un code (voir règles en tête de module)."""
    code = code.upper()
    if is_manufacturer_code(code):
        return LABEL_MANUFACTURER
    fr = (fr_labels if fr_labels is not None else load_fr_labels()).get(code)
    if fr:
        return fr
    en = _english_label(code)
    if en:
        return f"{en} {UNTRANSLATED_SUFFIX}"
    return LABEL_UNKNOWN


# -- scan -------------------------------------------------------------------


@dataclass(frozen=True)
class DtcEntry:
    kind: str  # stored | pending | permanent
    code: str
    label: str


@dataclass
class ScanResult:
    vin: str | None
    entries: list[DtcEntry]
    pending_available: bool
    permanent_available: bool
    freeze_frame: FreezeFrame | None

    def codes(self, kind: str) -> list[str]:
        return [e.code for e in self.entries if e.kind == kind]

    @property
    def clearable_codes(self) -> list[str]:
        """Codes que le mode 04 peut effacer (stockés + en attente)."""
        return self.codes("stored") + [c for c in self.codes("pending") if c not in self.codes("stored")]

    @property
    def is_empty(self) -> bool:
        return not self.entries


def build_entries(readout: DtcReadout, fr_labels: dict[str, str] | None = None) -> list[DtcEntry]:
    entries: list[DtcEntry] = []
    for kind in KINDS:
        for code in getattr(readout, kind) or []:
            entries.append(DtcEntry(kind, code, describe(code, fr_labels)))
    return entries


def scan(backend: Backend, fr_labels: dict[str, str] | None = None) -> ScanResult:
    """Lit VIN, DTC (stockés / en attente / permanents) et la freeze frame."""
    vin = backend.get_vin()
    readout = backend.read_dtcs()
    entries = build_entries(readout, fr_labels)
    # La freeze frame n'a de sens que s'il existe un code. Le mode 02 n'expose
    # en pratique que la trame 0, liée à un seul DTC (le déclencheur).
    freeze = backend.read_freeze_frame(0) if entries else None
    return ScanResult(
        vin=vin,
        entries=entries,
        pending_available=readout.pending is not None,
        permanent_available=readout.permanent is not None,
        freeze_frame=freeze,
    )


def record_scan(db: Database, source: str, vehicle_id: int, command: str,
                result: ScanResult) -> int:
    """Enregistre une lecture (session + DTC + freeze frame) ; renvoie l'id de session."""
    session_id = db.start_session(vehicle_id, command, source, result.vin)
    db.save_dtcs(session_id, [(e.kind, e.code, e.label) for e in result.entries])
    if result.freeze_frame:
        ff = result.freeze_frame
        db.save_freeze_frame(session_id, ff.dtc, ff.values, ff.frame)
    return session_id


@dataclass
class ClearResult:
    accepted: bool  # le calculateur a accepté la commande mode 04
    remaining: list[str] = field(default_factory=list)  # stockés/en attente restants
    permanent: list[str] = field(default_factory=list)  # permanents (non effaçables)

    @property
    def success(self) -> bool:
        return self.accepted and not self.remaining


def clear(backend: Backend) -> ClearResult:
    """Mode 04, puis relecture pour vérifier le résultat.

    À appeler seulement après confirmation de l'utilisateur ET sauvegarde en base.
    """
    accepted = backend.clear_dtcs()
    after = backend.read_dtcs()
    return ClearResult(
        accepted=accepted,
        remaining=list(after.stored) + [c for c in (after.pending or []) if c not in after.stored],
        permanent=list(after.permanent or []),
    )


def clear_with_backup(backend: Backend, db: Database, vehicle_id: int,
                      result: ScanResult) -> tuple[ClearResult, int]:
    """Sauvegarde DTC + freeze frame en base, PUIS efface (mode 04) et relit.

    `result` est la lecture à sauvegarder (à faire juste avant, après confirmation
    de l'utilisateur). Si la sauvegarde échoue, l'exception remonte et rien n'est
    effacé. Renvoie (résultat de l'effacement, id de la session « clear »).
    """
    session_id = record_scan(db, backend.name, vehicle_id, "clear", result)
    before = result.clearable_codes
    try:
        outcome = clear(backend)
    except Exception as exc:
        db.save_clear_event(session_id, False, before, before, result.codes("permanent"),
                            note=str(exc))
        raise
    note = None if outcome.accepted else "commande mode 04 non acquittée par le calculateur"
    db.save_clear_event(session_id, outcome.success, before, outcome.remaining,
                        outcome.permanent, note=note)
    return outcome, session_id
