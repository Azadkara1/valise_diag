"""État partagé de l'application (connexion, véhicule, VIN) et passerelle vers les workers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, Signal

from .. import vin as vinlib
from ..connection import Backend, ObdBackend, SimBackend
from ..db import Database
from ..ecu.recipe import Recipe
from ..ecu.sim_ecu import SimEcu, SimLink
from ..ecu.transport import Elm327Link, FrameLog, IsoTpLink
from ..profiles import Profile, list_profiles
from . import workers


class AppState(QObject):
    connection_changed = Signal()
    vehicle_changed = Signal()
    vin_changed = Signal()
    history_changed = Signal()
    busy_changed = Signal(bool)
    message = Signal(str, str)  # (niveau : error|warn|info|ok, texte)

    def __init__(self, data_dir: Path, sim: str | None = None, port: str | None = None,
                 sim_reset: bool = False, executor: workers.BackendExecutor | None = None) -> None:
        super().__init__()
        self.data_dir = Path(data_dir)
        self.executor = executor or workers.BackendExecutor()
        self.executor.busy_changed.connect(self.busy_changed)
        self.executor.internal_error.connect(lambda text: self.message.emit("error", text))

        self.profiles: list[Profile] = list_profiles()
        self.profile: Profile | None = None
        self.sim = sim  # None = dongle réel ; sinon texte du scénario de simulation
        self.port = port
        self.sim_reset = sim_reset

        self.backend: Backend | None = None
        self.connecting = False
        self.entered_vin = ""  # VIN saisi par l'utilisateur
        self.read_vin: str | None = None  # VIN lu dans la voiture (mode 09)
        self.vehicle_id: int | None = None
        self._warned_mismatch: tuple[str, str] | None = None

        # module constructeur : journal des trames partagé, faux calculateurs (simulation)
        self.ecu_log = FrameLog()
        self._sim_ecus: dict[tuple, SimEcu] = {}

    # -- propriétés --------------------------------------------------------

    @property
    def is_sim(self) -> bool:
        return self.sim is not None

    @property
    def connected(self) -> bool:
        return self.backend is not None

    @property
    def busy(self) -> bool:
        return self.executor.busy

    @property
    def ready(self) -> bool:
        """Connecté ET véhicule choisi : les actions sur la voiture sont possibles."""
        return self.connected and self.profile is not None

    @property
    def db_path(self) -> Path:
        # Base séparée pour la simulation (comme la CLI).
        return self.data_dir / ("valise_sim.db" if self.is_sim else "valise.db")

    def connection_text(self) -> tuple[str, str]:
        """(texte, niveau de badge) pour le bandeau."""
        if self.connecting:
            return "Connexion en cours...", "info"
        if not self.connected:
            return "Non connecté", "neutral"
        if self.is_sim:
            return f"Simulation : {self.backend.name.removeprefix('sim:')}", "info"
        return self.backend.name.removeprefix("obd:"), "ok"

    def vehicle_text(self) -> str:
        return self.profile.nom if self.profile else "Aucun véhicule choisi"

    def vin_text(self) -> str:
        return self.entered_vin or self.read_vin or "-"

    @property
    def vin_mismatch(self) -> bool:
        return bool(
            self.entered_vin and self.read_vin and not vinlib.same_vin(self.entered_vin, self.read_vin)
        )

    # -- outils ------------------------------------------------------------

    def run(self, fn: Callable[[], Any], on_ok: Callable[[Any], None] | None = None,
            on_err: Callable[[str], None] | None = None) -> None:
        """Lance fn() hors du thread UI ; par défaut, une erreur s'affiche dans la barre de message."""
        self.executor.submit(fn, on_ok, on_err or (lambda text: self.message.emit("error", text)))

    def open_db(self) -> Database:
        return Database(self.db_path)

    # -- module constructeur -------------------------------------------------

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    def make_ecu_link(self, recipe: Recipe) -> IsoTpLink:
        """Liaison vers le calculateur de la recette : faux calculateur en simulation, ELM327 sinon."""
        if self.is_sim:
            key = (recipe.id, recipe.request_id, recipe.response_id, recipe.did, recipe.new_value, recipe.action,
                   recipe.session_diagnostic)
            ecu = self._sim_ecus.setdefault(key, SimEcu.from_recipe(recipe))
            return SimLink(ecu, self.ecu_log)
        return Elm327Link(self.ecu_log, port=self.port)

    def ecu_context(self, recipe: Recipe) -> workers.EcuContext:
        return workers.EcuContext(
            db_path=self.db_path, backups_dir=self.backups_dir, log=self.ecu_log,
            link=self.make_ecu_link(recipe),
            source_label="simulation" if self.is_sim else "ELM327",
        )

    # -- véhicule ----------------------------------------------------------

    def set_profile(self, profile_id: str | None) -> None:
        profile = next((p for p in self.profiles if p.id == profile_id), None)
        if profile is self.profile:
            return
        self.profile = profile
        self.vehicle_id = None
        self.entered_vin = ""
        self._warned_mismatch = None
        if profile and self.db_path.exists():  # on ne crée pas de base juste en regardant
            with self.open_db() as db:
                row = db.find_vehicle(profile.id)
                if row:
                    self.vehicle_id = row["id"]
                    self.entered_vin = row["vin"] or ""
        self.vehicle_changed.emit()
        self.vin_changed.emit()
        if self.is_sim and self.connected:
            self.reconnect()  # l'état de simulation est propre à chaque profil

    def set_entered_vin(self, text: str) -> None:
        text = vinlib.normalize(text)
        if text != self.entered_vin:
            self.entered_vin = text
            self.vin_changed.emit()
            self._warn_if_mismatch()

    def save_vehicle(self) -> bool:
        """Enregistre le véhicule choisi avec son VIN saisi. False si le VIN est invalide."""
        if self.profile is None:
            self.message.emit("error", "Choisissez d'abord un véhicule.")
            return False
        errors = vinlib.format_errors(self.entered_vin) if self.entered_vin else []
        if errors:
            self.message.emit("error", " ".join(errors))
            return False
        with self.open_db() as db:
            self.vehicle_id = db.save_vehicle(self.profile.id, self.profile.nom, self.entered_vin or None)
        self.vehicle_changed.emit()
        self.history_changed.emit()
        suffix = f" (VIN {self.entered_vin})" if self.entered_vin else " (sans VIN)"
        self.message.emit("ok", f"Véhicule enregistré : {self.profile.nom}{suffix}.")
        return True

    def set_read_vin(self, vin: str | None) -> None:
        self.read_vin = vinlib.normalize(vin) if vin else None
        self.vin_changed.emit()
        self._warn_if_mismatch()

    def _warn_if_mismatch(self) -> None:
        if not self.vin_mismatch:
            self._warned_mismatch = None
            return
        pair = (self.entered_vin, self.read_vin or "")
        if pair != self._warned_mismatch:
            self._warned_mismatch = pair
            self.message.emit(
                "warn",
                f"Attention : le VIN lu dans la voiture ({self.read_vin}) est différent du VIN saisi "
                f"({self.entered_vin}). Vérifiez que vous êtes connecté au bon véhicule.",
            )

    # -- connexion ---------------------------------------------------------

    def _make_backend(self) -> Backend:
        if self.is_sim:
            return SimBackend(
                self.sim,
                state_path=self.data_dir / "sim_state.json",
                profile_id=self.profile.id if self.profile else "default",
                reset=self.sim_reset,
            )
        return ObdBackend(self.port)

    def set_source(self, sim: str | None) -> None:
        """Change de source (dongle / scénario de simulation) ; déconnecte l'ancienne."""
        if sim == self.sim:
            return
        self.disconnect()
        self.sim = sim
        self.vehicle_id = None
        self.set_profile_refresh()
        self.connection_changed.emit()

    def set_profile_refresh(self) -> None:
        """Recharge le véhicule depuis la base de la source courante (sim ou réel)."""
        current = self.profile.id if self.profile else None
        self.profile = None
        self.set_profile(current)

    def connect(self) -> None:
        if self.connected or self.connecting:
            return
        try:
            backend = self._make_backend()
        except Exception as exc:  # scénario de simulation invalide, etc.
            self.message.emit("error", str(exc))
            return
        self.connecting = True
        self.connection_changed.emit()

        def done(_b) -> None:
            self.connecting = False
            self.backend = backend
            self.sim_reset = False  # la restauration ne vaut qu'à la première connexion
            self.connection_changed.emit()
            if backend.notice:
                self.message.emit("info", backend.notice)

        def failed(text: str) -> None:
            self.connecting = False
            self.connection_changed.emit()
            self.message.emit("error", text)

        self.run(lambda: workers.op_connect(backend), done, failed)

    def disconnect(self) -> None:
        backend, self.backend = self.backend, None
        self.read_vin = None
        self._warned_mismatch = None
        if backend is not None:
            self.run(lambda: workers.op_disconnect(backend))
        self.connection_changed.emit()
        self.vin_changed.emit()

    def reconnect(self) -> None:
        self.disconnect()
        self.connect()

    def shutdown(self) -> None:
        """Fermeture propre : attend le worker, puis ferme la connexion."""
        self.executor.wait()
        backend, self.backend = self.backend, None
        if backend is not None:
            try:
                backend.close()
            except Exception:  # fermeture : rien d'utile à montrer à l'utilisateur
                pass

    # -- opérations haut niveau (utilisées par les pages) -------------------

    def read_vin_from_car(self) -> None:
        backend = self.backend
        if backend is None:
            self.message.emit("error", "Connectez-vous d'abord à la voiture.")
            return

        def done(vin: str | None) -> None:
            if not vin:
                self.message.emit(
                    "warn", "La voiture n'a pas communiqué son VIN (information non disponible sur ce véhicule)."
                )
                return
            self.set_read_vin(vin)
            if not self.entered_vin:
                self.set_entered_vin(vin)

        self.run(lambda: workers.op_read_vin(backend), done)
