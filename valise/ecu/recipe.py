"""Recettes constructeur : chargement et validation du schéma (JSON).

Une recette décrit UNE opération sur UN calculateur. Toutes les valeurs propres au véhicule (adresses,
identifiants, valeurs) viennent de la recette, que l'utilisateur remplit depuis une source vérifiée.

Trois états au chargement :
  * ok          : recette valide et complète -> utilisable ;
  * incomplete  : au moins un champ vaut « A_RENSEIGNER » -> inutilisable (modèle à compléter) ;
  * rejected    : fichier illisible, schéma invalide, catégorie interdite... -> refusée, avec la raison.

Un objet `Recipe` n'existe que pour une recette `ok` : le code d'exécution ne peut donc pas recevoir
une recette incomplète ou interdite.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import safety
from .transport import PROTOCOLS, ELM_MAX_REQUEST_BYTES

RECIPES_DIR = Path(__file__).resolve().parent / "recipes"
PLACEHOLDER = "A_RENSEIGNER"

ACTIONS = ("lire_dtc", "effacer_dtc", "lire_param", "ecrire_param")
SESSIONS = ("par_defaut", "etendue")
STATUS_UNVERIFIED = "NON_VERIFIE"
STATUS_VALIDATED = "VALIDE"
STATUSES = (STATUS_UNVERIFIED, STATUS_VALIDATED)

_TOP_KEYS = {
    "id", "nom", "profil_vehicule", "categorie", "calculateur", "protocole", "session_diagnostic",
    "action", "lecture", "ecriture", "source", "statut", "notes_validation", "date_validation",
}
_CALC_KEYS = {"nom", "adresse_requete", "adresse_reponse"}
_READ_KEYS = {"did", "masque_statut", "interpretation"}
_WRITE_KEYS = {"did", "valeur", "valeur_libelle", "groupe_dtc"}

_ID_RE = re.compile(r"^[a-z0-9_]+$")
_CAN_ID_RE = re.compile(r"^[0-9A-Fa-f]{3}$")
_DID_RE = re.compile(r"^[0-9A-Fa-f]{4}$")
_BYTE_RE = re.compile(r"^[0-9A-Fa-f]{2}$")
_GROUP_RE = re.compile(r"^[0-9A-Fa-f]{6}$")
_VALUE_RE = re.compile(r"^(?:[0-9A-Fa-f]{2})+$")

OK, INCOMPLETE, REJECTED = "ok", "incomplete", "rejected"


@dataclass(frozen=True)
class Recipe:
    id: str
    nom: str
    profil_vehicule: str
    categorie: str
    calculateur_nom: str
    request_id: int
    response_id: int
    protocole: str
    session_diagnostic: str
    action: str
    source: str
    statut: str
    notes_validation: str
    date_validation: str | None
    # paramètres de l'action (octets déjà décodés)
    did: bytes | None = None
    status_mask: int | None = None
    new_value: bytes | None = None
    dtc_group: bytes | None = None
    interpretation: dict = field(default_factory=dict)  # hex majuscule -> libellé
    value_label: str = ""
    path: Path | None = None

    @property
    def validated(self) -> bool:
        return self.statut == STATUS_VALIDATED

    @property
    def writes(self) -> bool:
        return self.action in ("ecrire_param", "effacer_dtc")

    def describe_value(self, value: bytes) -> str:
        """« 01 » ou « 01 (libellé de la recette) »."""
        text = " ".join(f"{b:02X}" for b in value) or "(vide)"
        label = self.interpretation.get(value.hex().upper())
        return f"{text} ({label})" if label else text


@dataclass
class LoadedRecipe:
    path: Path
    state: str  # ok | incomplete | rejected
    title: str
    problems: list[str] = field(default_factory=list)
    recipe: Recipe | None = None  # seulement si state == ok
    profil_vehicule: str = ""
    statut: str = STATUS_UNVERIFIED
    categorie: str = ""
    action: str = ""
    calculateur_nom: str = ""

    @property
    def usable(self) -> bool:
        return self.state == OK


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------


def _is_placeholder(value) -> bool:
    return isinstance(value, str) and value.strip().upper() == PLACEHOLDER


def _find_placeholders(node, prefix: str = "") -> list[str]:
    """Chemins de tous les champs valant A_RENSEIGNER (les clés « _xxx » et notes sont ignorées)."""
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).startswith("_") or key in ("notes_validation",):
                continue
            found += _find_placeholders(value, f"{prefix}{key}.")
    elif _is_placeholder(node):
        found.append(prefix.rstrip("."))
    return found


class _Checker:
    """Accumule les erreurs de schéma d'une recette."""

    def __init__(self, raw: dict) -> None:
        self.raw = raw
        self.errors: list[str] = []

    def section(self, key: str, allowed: set[str], required: bool) -> dict:
        value = self.raw.get(key)
        if value is None:
            if required:
                self.errors.append(f"section « {key} » manquante")
            return {}
        if not isinstance(value, dict):
            self.errors.append(f"« {key} » doit être un objet")
            return {}
        unknown = sorted(k for k in value if k not in allowed and not str(k).startswith("_"))
        if unknown:
            self.errors.append(f"champ(s) inconnu(s) dans « {key} » : {', '.join(unknown)}")
        return value

    def text(self, container: dict, key: str, label: str) -> str | None:
        value = container.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            self.errors.append(f"« {label} » manquant")
            return None
        if not isinstance(value, str):
            self.errors.append(f"« {label} » doit être du texte")
            return None
        return value.strip()

    def pattern(self, container: dict, key: str, label: str, regex: re.Pattern, hint: str) -> str | None:
        value = self.text(container, key, label)
        if value is None or _is_placeholder(value):
            return None  # absent -> erreur déjà notée ; placeholder -> recette incomplète
        if not regex.match(value):
            self.errors.append(f"« {label} » invalide : {hint}")
            return None
        return value


def load_recipe_file(path: Path) -> LoadedRecipe:
    path = Path(path)
    loaded = LoadedRecipe(path=path, state=REJECTED, title=path.stem)

    def reject(*reasons: str) -> LoadedRecipe:
        loaded.state = REJECTED
        loaded.problems = list(reasons)
        return loaded

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return reject(f"fichier illisible : {exc}")
    if not isinstance(raw, dict):
        return reject("le fichier doit contenir un objet JSON")

    title = raw.get("nom") if isinstance(raw.get("nom"), str) and raw.get("nom").strip() else raw.get("id")
    loaded.title = str(title or path.stem)
    for attr, key in (("profil_vehicule", "profil_vehicule"), ("categorie", "categorie"), ("action", "action")):
        if isinstance(raw.get(key), str):
            setattr(loaded, attr, raw[key])
    if raw.get("statut") in STATUSES:
        loaded.statut = raw["statut"]
    if isinstance(raw.get("calculateur"), dict) and isinstance(raw["calculateur"].get("nom"), str):
        loaded.calculateur_nom = raw["calculateur"]["nom"]

    # -- 1) interdits : avant toute autre analyse -------------------------------------------------
    for label, text in (("catégorie", raw.get("categorie")), ("identifiant", raw.get("id")),
                        ("nom", raw.get("nom"))):
        if isinstance(text, str):
            topic = safety.forbidden_topic(text)
            if topic:
                return reject(
                    f"Fonction interdite ({topic}) détectée dans la {label} : « {text} ». "
                    f"Non pris en charge : {safety.UNSUPPORTED_TEXT}."
                )
    for label, text in (("identifiant", raw.get("id")), ("nom", raw.get("nom")),
                        ("catégorie", raw.get("categorie"))):
        if isinstance(text, str) and safety.suppresses_warning_lamp(text):
            return reject(f"Fonction interdite : empêcher un voyant de s'allumer ({label} : « {text} »).")

    # -- 2) schéma ----------------------------------------------------------------------------------
    check = _Checker(raw)
    unknown = sorted(k for k in raw if k not in _TOP_KEYS and not str(k).startswith("_"))
    if unknown:
        check.errors.append(f"champ(s) inconnu(s) : {', '.join(unknown)}")

    recipe_id = check.pattern(raw, "id", "id", _ID_RE, "minuscules, chiffres et _ uniquement")
    nom = check.text(raw, "nom", "nom")
    profil = check.text(raw, "profil_vehicule", "profil_vehicule")
    categorie = check.text(raw, "categorie", "categorie")
    source = check.text(raw, "source", "source")

    calc = check.section("calculateur", _CALC_KEYS, required=True)
    calc_nom = check.text(calc, "nom", "calculateur.nom") if calc else None
    req = check.pattern(calc, "adresse_requete", "calculateur.adresse_requete", _CAN_ID_RE,
                        "3 chiffres hexadécimaux (identifiant CAN 11 bits)") if calc else None
    resp = check.pattern(calc, "adresse_reponse", "calculateur.adresse_reponse", _CAN_ID_RE,
                         "3 chiffres hexadécimaux (identifiant CAN 11 bits)") if calc else None
    for label, value in (("adresse_requete", req), ("adresse_reponse", resp)):
        if value is not None and int(value, 16) > 0x7FF:
            check.errors.append(f"« calculateur.{label} » dépasse 0x7FF (CAN 11 bits)")

    protocole = check.text(raw, "protocole", "protocole")
    if protocole and not _is_placeholder(protocole) and protocole not in PROTOCOLS:
        check.errors.append(f"« protocole » non pris en charge : {protocole} (acceptés : {', '.join(PROTOCOLS)})")
    session = check.text(raw, "session_diagnostic", "session_diagnostic")
    if session and not _is_placeholder(session) and session not in SESSIONS:
        check.errors.append(
            f"« session_diagnostic » invalide : {session} (acceptés : {', '.join(SESSIONS)} ; "
            "la session de programmation est refusée)")
    action = check.text(raw, "action", "action")
    if action and action not in ACTIONS and not _is_placeholder(action):
        check.errors.append(f"« action » invalide : {action} (acceptées : {', '.join(ACTIONS)})")

    statut = raw.get("statut")
    if statut not in STATUSES:
        check.errors.append(f"« statut » doit valoir {STATUS_UNVERIFIED} ou {STATUS_VALIDATED}")
    notes = raw.get("notes_validation", "")
    if not isinstance(notes, str):
        check.errors.append("« notes_validation » doit être du texte")
        notes = ""
    date_validation = raw.get("date_validation")
    if statut == STATUS_VALIDATED:
        if not notes.strip() or not isinstance(date_validation, str) or not _valid_date(date_validation):
            check.errors.append(
                "statut VALIDE sans note de validation ou sans date (AAAA-MM-JJ) : la validation est "
                "une action manuelle qui exige les deux")

    lecture = check.section("lecture", _READ_KEYS, required=action in ("lire_dtc", "effacer_dtc", "lire_param", "ecrire_param"))
    ecriture = check.section("ecriture", _WRITE_KEYS, required=action in ("ecrire_param", "effacer_dtc"))

    did = mask = value = group = None
    interpretation: dict = {}
    value_label = ""
    if action in ("lire_dtc", "effacer_dtc"):
        mask = check.pattern(lecture, "masque_statut", "lecture.masque_statut", _BYTE_RE,
                             "2 chiffres hexadécimaux") if lecture else None
    if action in ("lire_param", "ecrire_param"):
        did = check.pattern(lecture, "did", "lecture.did", _DID_RE, "4 chiffres hexadécimaux (2 octets)") if lecture else None
    if action == "effacer_dtc":
        group = check.pattern(ecriture, "groupe_dtc", "ecriture.groupe_dtc", _GROUP_RE,
                              "6 chiffres hexadécimaux (3 octets)") if ecriture else None
    if action == "ecrire_param":
        w_did = check.pattern(ecriture, "did", "ecriture.did", _DID_RE, "4 chiffres hexadécimaux (2 octets)") if ecriture else None
        value = check.pattern(ecriture, "valeur", "ecriture.valeur", _VALUE_RE,
                              "octets en hexadécimal (nombre pair de chiffres)") if ecriture else None
        if did and w_did and did.upper() != w_did.upper():
            check.errors.append(
                "« lecture.did » et « ecriture.did » doivent être identiques : un seul paramètre à la fois, "
                "relu après écriture")
        if value and len(value) // 2 + 3 > ELM_MAX_REQUEST_BYTES:
            check.errors.append(
                f"« ecriture.valeur » trop longue : l'ELM327 n'envoie que {ELM_MAX_REQUEST_BYTES} octets par "
                f"requête (soit {ELM_MAX_REQUEST_BYTES - 3} octets de valeur au plus)")
        value_label = str(ecriture.get("valeur_libelle", "")) if ecriture else ""
    if action in ("lire_dtc", "lire_param") and ecriture:
        check.errors.append("« ecriture » ne doit pas être renseignée pour une action de lecture")
    if action in ("lire_param", "ecrire_param") and lecture:
        interp = lecture.get("interpretation", {})
        if not isinstance(interp, dict):
            check.errors.append("« lecture.interpretation » doit être un objet {valeur hex: libellé}")
        else:
            for key, label in interp.items():
                if not isinstance(key, str) or not _VALUE_RE.match(key) or not isinstance(label, str):
                    check.errors.append(f"« lecture.interpretation » : entrée invalide {key!r}")
                else:
                    interpretation[key.upper()] = label

    if check.errors:
        return reject(*check.errors)

    # -- 3) champs à renseigner -> recette inutilisable ------------------------------------------------
    placeholders = _find_placeholders(raw)
    if placeholders:
        loaded.state = INCOMPLETE
        loaded.problems = [f"champ à renseigner : {p}" for p in placeholders]
        return loaded

    loaded.state = OK
    loaded.recipe = Recipe(
        id=recipe_id, nom=nom, profil_vehicule=profil, categorie=categorie, calculateur_nom=calc_nom,
        request_id=int(req, 16), response_id=int(resp, 16), protocole=protocole, session_diagnostic=session,
        action=action, source=source, statut=statut, notes_validation=notes.strip(),
        date_validation=date_validation if statut == STATUS_VALIDATED else None,
        did=bytes.fromhex(did) if did else None,
        status_mask=int(mask, 16) if mask else None,
        new_value=bytes.fromhex(value) if value else None,
        dtc_group=bytes.fromhex(group) if group else None,
        interpretation=interpretation, value_label=value_label, path=path,
    )
    return loaded


def _valid_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def load_recipes(directory: Path | None = None) -> list[LoadedRecipe]:
    """Charge tous les `*.json` du dossier (ordre alphabétique)."""
    directory = Path(directory) if directory else RECIPES_DIR
    if not directory.is_dir():
        return []
    return [load_recipe_file(p) for p in sorted(directory.glob("*.json"))]


# --------------------------------------------------------------------------
# Changement de statut (action MANUELLE explicite, jamais automatique)
# --------------------------------------------------------------------------


def _rewrite(path: Path, changes: dict) -> None:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    raw.update(changes)
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def mark_validated(path: Path, note: str, validation_date: str | None = None) -> None:
    """Passe la recette à VALIDE. Exige une note ; la date vaut aujourd'hui par défaut."""
    note = (note or "").strip()
    if not note:
        raise ValueError("une note de validation est obligatoire")
    validation_date = validation_date or date.today().isoformat()
    if not _valid_date(validation_date):
        raise ValueError("date invalide : format attendu AAAA-MM-JJ")
    loaded = load_recipe_file(Path(path))
    if not loaded.usable:
        raise ValueError("une recette incomplète ou refusée ne peut pas être validée")
    _rewrite(path, {"statut": STATUS_VALIDATED, "notes_validation": note, "date_validation": validation_date})


def mark_unverified(path: Path) -> None:
    """Retire la validation (retour à NON_VERIFIE) ; la note est conservée."""
    _rewrite(path, {"statut": STATUS_UNVERIFIED, "date_validation": None})
