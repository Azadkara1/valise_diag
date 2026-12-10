"""Exécution des appels au dongle HORS du thread UI.

Un seul thread de travail (QThreadPool à 1 fil) : les requêtes au dongle sont ainsi
sérialisées, ce qui est indispensable (une liaison série = une conversation à la fois).
Les résultats reviennent dans le thread UI par un signal (connexion en file d'attente).

Les fonctions `op_*` sont de simples fonctions Python (sans Qt) exécutées dans le
thread de travail ; elles ouvrent leur propre connexion SQLite (une connexion sqlite3
ne se partage pas entre threads).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

from .. import dtc
from ..connection import Backend, BackendError
from ..db import Database
from ..ecu.protocol import UdsError
from ..ecu.recipe import Recipe
from ..ecu.safety import SafetyViolation
from ..ecu.session import EcuError, EcuSession
from ..ecu.transport import FrameLog, IsoTpLink, TransportError
from ..profiles import Profile

log = logging.getLogger("valise.gui")

Callback = Callable[[Any], None]

# Erreurs « attendues » : leur message est déjà lisible, il est affiché tel quel.
READABLE_ERRORS = (BackendError, UdsError, TransportError, SafetyViolation, EcuError)


class _Bridge(QObject):
    """Vit dans le thread UI : reçoit (callback, valeur) émis depuis le thread de travail."""

    deliver = Signal(object)
    internal_error = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        # Méthode d'un QObject du thread UI : la connexion est mise en file d'attente.
        self.deliver.connect(self._on_deliver)

    @Slot(object)
    def _on_deliver(self, payload) -> None:
        callback, value = payload
        try:
            callback(value)
        except Exception as exc:  # une erreur d'affichage ne doit jamais devenir un traceback
            log.exception("erreur dans un rappel de l'interface")
            self.internal_error.emit(f"Erreur interne de l'interface : {exc}")


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], on_ok: Callback, on_err: Callback, bridge: _Bridge,
                 finished: Callable[[], None]) -> None:
        super().__init__()
        self._fn, self._on_ok, self._on_err = fn, on_ok, on_err
        self._bridge, self._finished = bridge, finished

    def run(self) -> None:
        try:
            value = self._fn()
        except READABLE_ERRORS as exc:
            payload = (self._on_err, str(exc))
        except Exception as exc:  # jamais de traceback pour l'utilisateur
            log.exception("erreur inattendue dans un worker")
            payload = (self._on_err, f"Erreur inattendue : {exc}")
        else:
            payload = (self._on_ok, value)
        self._bridge.deliver.emit(payload)
        self._finished()


class BackendExecutor(QObject):
    """File d'attente d'opérations dongle, exécutées l'une après l'autre hors du thread UI."""

    busy_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._bridge = _Bridge()
        self._pending = 0
        self.internal_error = self._bridge.internal_error

    @property
    def busy(self) -> bool:
        return self._pending > 0

    def submit(self, fn: Callable[[], Any], on_ok: Callback | None = None,
               on_err: Callback | None = None) -> None:
        """Exécute fn() dans le thread de travail ; on_ok/on_err sont appelés dans le thread UI."""
        was_idle = self._pending == 0
        self._pending += 1
        if was_idle:
            self.busy_changed.emit(True)

        def finished() -> None:
            # appelé depuis le thread de travail : on repasse par le thread UI
            self._bridge.deliver.emit((self._task_done, None))

        task = _Task(fn, on_ok or (lambda _v: None), on_err or (lambda _m: None), self._bridge, finished)
        self._pool.start(task)

    def _task_done(self, _value) -> None:
        self._pending -= 1
        if self._pending == 0:
            self.busy_changed.emit(False)

    def wait(self, timeout_ms: int = 15_000) -> bool:
        """Attend la fin des tâches en cours (fermeture de l'application)."""
        return self._pool.waitForDone(timeout_ms)


# --------------------------------------------------------------------------
# Opérations (exécutées dans le thread de travail)
# --------------------------------------------------------------------------


def op_connect(backend: Backend) -> Backend:
    backend.connect()
    return backend


def op_disconnect(backend: Backend) -> None:
    backend.close()


def op_read_vin(backend: Backend) -> str | None:
    return backend.get_vin()


def op_scan(backend: Backend, db_path: Path, profile: Profile) -> dtc.ScanResult:
    """Lecture complète + enregistrement d'une session « scan » (comme la CLI)."""
    result = dtc.scan(backend, marque=profile.marque)
    with Database(db_path) as db:
        vehicle_id = db.get_or_create_vehicle(profile.id, profile.nom)
        dtc.record_scan(db, backend.name, vehicle_id, "scan", result)
    return result


@dataclass
class ClearReport:
    before: dtc.ScanResult
    outcome: dtc.ClearResult | None  # None = rien à effacer, aucune commande envoyée


def op_clear(backend: Backend, db_path: Path, profile: Profile) -> ClearReport:
    """Relit, sauvegarde DTC + freeze frame, puis efface (dtc.clear_with_backup)."""
    before = dtc.scan(backend, marque=profile.marque)
    if not before.clearable_codes:
        return ClearReport(before, None)
    with Database(db_path) as db:
        vehicle_id = db.get_or_create_vehicle(profile.id, profile.nom)
        outcome, _session = dtc.clear_with_backup(backend, db, vehicle_id, before)
    return ClearReport(before, outcome)


def op_supported_pids(backend: Backend, names: list[str]) -> list[str]:
    return backend.supported_pids(names)


def op_read_live(backend: Backend, names: list[str]) -> dict[str, str]:
    return backend.read_live(names)


# --------------------------------------------------------------------------
# Module constructeur (expérimental)
# --------------------------------------------------------------------------


@dataclass
class EcuContext:
    """Tout ce qu'il faut pour ouvrir une session constructeur dans le thread de travail."""

    db_path: Path
    backups_dir: Path
    log: FrameLog
    link: IsoTpLink
    source_label: str


def run_ecu(ctx: EcuContext, recipe: Recipe, dry_run: bool, fn: Callable[[EcuSession], Any]) -> Any:
    """Ouvre la liaison, exécute fn(session), referme tout (base, liaison)."""
    with Database(ctx.db_path) as db, EcuSession(
        recipe, ctx.link, ctx.log, db, ctx.backups_dir, dry_run=dry_run, source_label=ctx.source_label
    ) as session:
        return fn(session)
