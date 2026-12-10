"""Aides communes aux tests du module constructeur.

TOUTES les valeurs ci-dessous (adresses, identifiant, octets) sont des valeurs de TEST sans rapport
avec un véhicule réel.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from valise.db import Database
from valise.ecu import recipe as recipe_mod
from valise.ecu.session import Checklist, EcuSession
from valise.ecu.sim_ecu import SimEcu, SimLink
from valise.ecu.transport import FrameLog

TEST_REQ, TEST_RESP, TEST_DID = "7A0", "7A8", "1234"

BASE = {
    "id": "test_param",
    "nom": "Paramètre de test",
    "profil_vehicule": "clio3",
    "categorie": "confort",
    "calculateur": {"nom": "Calculateur de test", "adresse_requete": TEST_REQ, "adresse_reponse": TEST_RESP},
    "protocole": "CAN_11bit_500k",
    "session_diagnostic": "etendue",
    "action": "ecrire_param",
    "lecture": {"did": TEST_DID, "interpretation": {"00": "désactivé", "01": "activé"}},
    "ecriture": {"did": TEST_DID, "valeur": "01"},
    "source": "source de test",
    "statut": "NON_VERIFIE",
    "notes_validation": "",
}

DTC_BASE = {
    **BASE,
    "id": "test_dtc",
    "nom": "Défauts de test",
    "categorie": "diagnostic",
    "action": "effacer_dtc",
    "lecture": {"masque_statut": "FF"},
    "ecriture": {"groupe_dtc": "FFFFFF"},
}


def recipe_dict(**changes) -> dict:
    data = copy.deepcopy(BASE)
    data.update(changes)
    return data


def write_recipe(directory: Path, data: dict, name: str | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name or data.get('id', 'recette')}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_ok(directory: Path, data: dict):
    loaded = recipe_mod.load_recipe_file(write_recipe(directory, data))
    assert loaded.usable, loaded.problems
    return loaded.recipe


class Bench:
    """Banc d'essai : recette + faux calculateur + base + journal."""

    def __init__(self, tmp_path: Path, data: dict | None = None, ecu: SimEcu | None = None) -> None:
        self.tmp = tmp_path
        self.data = data or recipe_dict()
        self.recipe = load_ok(tmp_path / "recipes", self.data)
        self.ecu = ecu or SimEcu.from_recipe(self.recipe)
        self.log = FrameLog()
        self.db = Database(tmp_path / "bench.db")
        self.backups = tmp_path / "backups"
        self.checklist = Checklist(True, True)

    def session(self, dry_run: bool = True) -> EcuSession:
        return EcuSession(self.recipe, SimLink(self.ecu, self.log), self.log, self.db,
                          self.backups, dry_run=dry_run, source_label="simulation")

    def dry_run_write(self) -> None:
        """Un essai à blanc complet, qui aboutit (préalable à toute écriture réelle)."""
        with self.session(True) as s:
            plan = s.prepare_write(self.checklist)
            s.commit_write(plan, "JE COMPRENDS", self.checklist)

    def dry_run_clear(self) -> None:
        with self.session(True) as s:
            plan = s.prepare_clear(self.checklist)
            s.commit_clear(plan, "JE COMPRENDS", True, self.checklist)

    def value(self) -> bytes:
        return self.ecu.params[bytes.fromhex(TEST_DID)]

    def close(self) -> None:
        self.db.close()
