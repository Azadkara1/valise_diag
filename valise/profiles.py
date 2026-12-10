"""Chargement des profils véhicule (profiles/*.json)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import PROFILES_DIR


class ProfileError(Exception):
    """Profil introuvable ou invalide."""


@dataclass(frozen=True)
class Profile:
    id: str
    nom: str
    marque: str
    modele: str
    annee: int | None
    carburant: str | None  # None = inconnu, à renseigner plus tard
    notes: str
    limites_obd: str

    @property
    def carburant_affiche(self) -> str:
        return self.carburant or "inconnu"

    @property
    def annee_affichee(self) -> str:
        return str(self.annee) if self.annee is not None else "inconnue"


_REQUIRED = ("id", "nom", "marque", "modele", "annee", "carburant", "notes", "limites_obd")


def _parse(path: Path) -> Profile:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProfileError(f"Profil illisible ({path.name}) : {exc}") from exc
    missing = [k for k in _REQUIRED if k not in raw]
    if missing:
        raise ProfileError(f"Profil {path.name} : champs manquants : {', '.join(missing)}")
    return Profile(**{k: raw[k] for k in _REQUIRED})


def list_profiles(directory: Path | None = None) -> list[Profile]:
    directory = directory or PROFILES_DIR
    return [_parse(p) for p in sorted(directory.glob("*.json"))]


def load_profile(profile_id: str, directory: Path | None = None) -> Profile:
    for profile in list_profiles(directory):
        if profile.id == profile_id:
            return profile
    known = ", ".join(p.id for p in list_profiles(directory)) or "aucun"
    raise ProfileError(f"Profil inconnu : « {profile_id} ». Profils disponibles : {known}.")
