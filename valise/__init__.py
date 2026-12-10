"""Valise de diagnostic OBD-II (lecture / effacement des DTC uniquement)."""

from __future__ import annotations

from pathlib import Path

__version__ = "0.1.0"

# Racine du projet : dossier qui contient valise/, profiles/ et data/.
ROOT_DIR = Path(__file__).resolve().parent.parent
PROFILES_DIR = ROOT_DIR / "profiles"
DATA_DIR = ROOT_DIR / "data"
