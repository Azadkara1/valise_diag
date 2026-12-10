"""Logique VIN, sans dépendance à Qt.

  * le FORMAT (17 caractères, ni I, ni O, ni Q) est la seule vérification bloquante ;
  * la clé de contrôle (position 9) est calculée à titre INFORMATIF : elle n'est
    obligatoire qu'en Amérique du Nord, beaucoup de VIN européens ne la respectent pas ;
  * le fabricant n'est déduit que d'une petite table de préfixes (WMI) certains ;
  * la lettre de l'année (position 10) est indicative (usage non uniforme hors Amérique du Nord).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

VIN_LENGTH = 17
FORBIDDEN_LETTERS = "IOQ"
UNKNOWN = "inconnu"

# Caractères autorisés dans un VIN : chiffres et lettres, sauf I, O, Q.
ALLOWED_CHARS = "ABCDEFGHJKLMNPRSTUVWXYZ0123456789"
_ALLOWED_RE = re.compile(r"^[A-HJ-NPR-Z0-9]*$")

# Translittération pour la clé de contrôle (ISO 3779 / 49 CFR 565).
_TRANSLITERATION = {
    **{str(d): d for d in range(10)},
    **dict(zip("ABCDEFGH", range(1, 9))),
    **dict(zip("JKLMN", range(1, 6))),
    "P": 7, "R": 9,
    **dict(zip("STUVWXYZ", [2, 3, 4, 5, 6, 7, 8, 9])),
}
_WEIGHTS = (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2)

# Préfixes constructeur (3 premiers caractères) dont je suis sûr. Un constructeur
# a souvent plusieurs préfixes : un préfixe absent de la table ne veut pas dire
# « constructeur inconnu » au sens large, seulement « non répertorié ici ».
_WMI = {
    "VF1": "Renault",
    "VF3": "Peugeot",
    "VF7": "Citroën",
    "WAU": "Audi",
    "WA1": "Audi",
    "WVW": "Volkswagen",
    "WVG": "Volkswagen",
    "WBA": "BMW",
    "WDB": "Mercedes-Benz",
    "WF0": "Ford (Allemagne)",
    "VSS": "SEAT",
    "TMB": "Škoda",
    "ZFA": "Fiat",
}

# Lettre/chiffre de la position 10 -> année (cycle de 30 ans à partir de 1980 : A = 1980/2010).
_YEAR_CODES = "ABCDEFGHJKLMNPRSTVWXY123456789"
_FIRST_YEAR = 1980


def normalize(text: str) -> str:
    """Majuscules, sans espaces ni tirets."""
    return re.sub(r"[\s\-]", "", text or "").upper()


def sanitize(text: str) -> tuple[str, bool]:
    """Nettoie une saisie : majuscules, sans espaces/tirets, caractères interdits retirés, 17 max.

    Renvoie (texte propre, True si des lettres I/O/Q ont été retirées).
    """
    normalized = normalize(text)
    dropped_forbidden = any(c in FORBIDDEN_LETTERS for c in normalized)
    kept = "".join(c for c in normalized if c in ALLOWED_CHARS)
    return kept[:VIN_LENGTH], dropped_forbidden


def format_errors(vin: str) -> list[str]:
    """Liste des problèmes de format (vide = format correct). Messages en français."""
    errors: list[str] = []
    if len(vin) != VIN_LENGTH:
        errors.append(f"Un VIN contient exactement {VIN_LENGTH} caractères ({len(vin)} saisis).")
    forbidden = sorted({c for c in vin if c in FORBIDDEN_LETTERS})
    if forbidden:
        errors.append(f"Les lettres I, O et Q sont interdites dans un VIN (trouvé : {', '.join(forbidden)}).")
    other = sorted({c for c in vin if c not in ALLOWED_CHARS and c not in FORBIDDEN_LETTERS})
    if other:
        errors.append(f"Caractères non autorisés : {' '.join(other)}. Seuls les chiffres et les lettres sont admis.")
    return errors


def is_valid_format(vin: str) -> bool:
    return not format_errors(vin)


def compute_check_digit(vin: str) -> str | None:
    """Clé de contrôle attendue en position 9 ('0'-'9' ou 'X'), None si incalculable."""
    if len(vin) != VIN_LENGTH or not _ALLOWED_RE.match(vin):
        return None
    total = sum(_TRANSLITERATION[c] * w for c, w in zip(vin, _WEIGHTS))
    remainder = total % 11
    return "X" if remainder == 10 else str(remainder)


def check_digit_matches(vin: str) -> bool | None:
    """True/False si la clé se vérifie, None si le VIN n'est pas calculable."""
    expected = compute_check_digit(vin)
    if expected is None:
        return None
    return vin[8] == expected


def manufacturer(vin: str) -> str:
    """Fabricant déduit des 3 premiers caractères, « inconnu » si non répertorié."""
    return _WMI.get(vin[:3], UNKNOWN)


def model_year_candidates(vin: str, today: date | None = None) -> list[int]:
    """Années possibles d'après la position 10 (plus récente d'abord). Indicatif."""
    if len(vin) < 10 or vin[9] not in _YEAR_CODES:
        return []
    limit = (today or date.today()).year + 1  # un millésime peut être annoncé un an avant
    base = _FIRST_YEAR + _YEAR_CODES.index(vin[9])
    return sorted((y for y in range(base, limit + 1, 30)), reverse=True)


@dataclass(frozen=True)
class VinInfo:
    vin: str
    format_ok: bool
    errors: list[str] = field(default_factory=list)
    expected_check_digit: str | None = None
    check_digit_ok: bool | None = None  # None = non calculable
    manufacturer: str = UNKNOWN
    year_candidates: list[int] = field(default_factory=list)

    def year_text(self) -> str:
        if not self.year_candidates:
            return "indéterminée"
        first, *others = self.year_candidates
        return f"{first}" + (f" (ou {', '.join(map(str, others))})" if others else "")


def analyze(text: str, today: date | None = None) -> VinInfo:
    vin = normalize(text)
    errors = format_errors(vin)
    if errors:
        return VinInfo(vin=vin, format_ok=False, errors=errors)
    return VinInfo(
        vin=vin,
        format_ok=True,
        expected_check_digit=compute_check_digit(vin),
        check_digit_ok=check_digit_matches(vin),
        manufacturer=manufacturer(vin),
        year_candidates=model_year_candidates(vin, today),
    )


def same_vin(a: str | None, b: str | None) -> bool:
    return normalize(a or "") == normalize(b or "")
