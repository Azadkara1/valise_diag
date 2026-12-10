"""Garde-fous du module constructeur : interdits, services autorisés, checklist.

Ce module ne contient AUCUNE valeur propre à un véhicule. Les constantes ci-dessous sont soit des
règles de sécurité du projet, soit des valeurs définies par la norme ISO 14229-1 (numéros de service).
"""

from __future__ import annotations

import re
import unicodedata


class SafetyViolation(Exception):
    """Une règle de sécurité interdit l'opération (message lisible, en français)."""


# -- catégories et mots interdits ----------------------------------------------------------------

# Catégories refusées dès le chargement d'une recette (liste de l'utilisateur).
FORBIDDEN_CATEGORIES = ("immobiliseur", "kilometrage", "cles", "fap", "egr", "licence")

# Variantes orthographiques / synonymes reconnus (après normalisation : minuscules, sans accents).
_FORBIDDEN_TOKENS = {
    "immobiliseur": "immobiliseur", "immobilisateur": "immobiliseur", "immobilizer": "immobiliseur",
    "immo": "immobiliseur", "antidemarrage": "immobiliseur",
    "kilometrage": "kilometrage", "odometre": "kilometrage", "odometer": "kilometrage",
    "cle": "cles", "cles": "cles", "key": "cles", "keys": "cles",
    "fap": "fap", "dpf": "fap",
    "egr": "egr",
    "licence": "licence", "licences": "licence", "license": "licence", "licenses": "licence",
}

# Garde « voyant » (au mieux) : un nom de recette qui parle de supprimer / masquer un voyant.
_LAMP_TOKENS = {"voyant", "voyants", "lampe", "lampes", "mil", "temoin", "temoins"}
_SUPPRESS_TOKENS = {
    "desactiver", "desactivation", "supprimer", "suppression", "masquer", "masquage", "inhiber",
    "bloquer", "empecher", "eteindre", "couper", "eviter",
}

UNSUPPORTED_TEXT = "immobiliseur, kilométrage, clés, FAP/EGR, licences"


def normalize(text: str) -> str:
    """Minuscules, sans accents, tout ce qui n'est pas alphanumérique devient un espace."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    ascii_text = "".join(c for c in decomposed if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()


def forbidden_topic(text: str) -> str | None:
    """Catégorie interdite détectée dans `text` (immobiliseur, kilometrage, ...), sinon None."""
    for token in normalize(text).split():
        if token in _FORBIDDEN_TOKENS:
            return _FORBIDDEN_TOKENS[token]
    return None


def suppresses_warning_lamp(text: str) -> bool:
    """Détecte (au mieux) un intitulé du type « désactiver le voyant ... »."""
    tokens = set(normalize(text).split())
    return bool(tokens & _LAMP_TOKENS) and bool(tokens & _SUPPRESS_TOKENS)


# -- services UDS ------------------------------------------------------------------------------------

SID_SESSION_CONTROL = 0x10
SID_CLEAR_DTC = 0x14
SID_READ_DTC = 0x19
SID_READ_DID = 0x22
SID_SECURITY_ACCESS = 0x27  # JAMAIS utilisé
SID_WRITE_DID = 0x2E
SID_TESTER_PRESENT = 0x3E

# Les seuls services que ce module peut émettre (ISO 14229-1).
ALLOWED_SERVICES = frozenset({
    SID_SESSION_CONTROL, SID_CLEAR_DTC, SID_READ_DTC, SID_READ_DID, SID_WRITE_DID, SID_TESTER_PRESENT,
})
# Services qui modifient quelque chose dans le calculateur : jamais envoyés en dry-run.
WRITE_SERVICES = frozenset({SID_WRITE_DID, SID_CLEAR_DTC})

# 0x10 : sous-fonctions autorisées (01 = session par défaut, 03 = session étendue).
# La session de programmation (02) est refusée : le reflashage est hors périmètre.
ALLOWED_SESSION_SUBFUNCTIONS = frozenset({0x01, 0x03})

SECURITY_REFUSAL = (
    "Cette opération exige un accès sécurisé (service 0x27). Il n'est pas pris en charge et "
    "ne sera jamais contourné : l'opération est arrêtée."
)


def check_service(sid: int) -> None:
    """Refuse tout service hors liste blanche ; le 0x27 a son propre message."""
    if sid == SID_SECURITY_ACCESS:
        raise SafetyViolation(SECURITY_REFUSAL)
    if sid not in ALLOWED_SERVICES:
        raise SafetyViolation(f"Service UDS 0x{sid:02X} non autorisé par ce module.")


def check_request(payload: bytes) -> None:
    """Vérifie une requête UDS complète avant envoi."""
    if not payload:
        raise SafetyViolation("Requête UDS vide.")
    check_service(payload[0])
    if payload[0] == SID_SESSION_CONTROL:
        sub = payload[1] if len(payload) > 1 else None
        if sub not in ALLOWED_SESSION_SUBFUNCTIONS:
            raise SafetyViolation(
                "Seules la session par défaut (0x01) et la session étendue (0x03) sont autorisées ; "
                "la session de programmation est refusée."
            )


# -- checklist et confirmations ------------------------------------------------------------------

CHECKLIST_ITEMS = (
    ("battery_charger", "Un chargeur de batterie est branché."),
    ("ignition_on_engine_off", "Le contact est mis, moteur éteint."),
)
WRITE_PHRASE = "JE COMPRENDS"  # à taper pour une recette NON VÉRIFIÉE
SECURITY_SYSTEM_WARNING = "Système de sécurité : corrige la cause avant d'effacer."
DTC_CLEAR_EXPLANATION = (
    "L'effacement supprime les défauts mémorisés de ce calculateur. Si la cause n'est pas corrigée, "
    "le défaut reviendra. Les codes et leur état sont sauvegardés avant l'effacement."
)


def require_phrase(typed: str | None) -> None:
    if (typed or "").strip() != WRITE_PHRASE:
        raise SafetyViolation(
            f"Cette recette n'est pas vérifiée : il faut taper « {WRITE_PHRASE} » pour continuer."
        )
