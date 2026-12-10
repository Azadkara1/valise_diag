"""Fenêtre principale et point d'entrée : python -m valise.gui [--sim "P0420"] [--profile clio3]"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..cli import default_data_dir
from ..profiles import ProfileError, load_profile
from .pages.accueil import AccueilPage
from .pages.base import Page
from .pages.constructeur import ConstructeurPage
from .pages.defauts import DefautsPage
from .pages.historique import HistoriquePage
from .pages.live import LivePage
from .state import AppState
from .theme import apply_theme
from .widgets.bandeau import MessageBar, StatusBanner
from .widgets.cartes import make_label

APP_TITLE = "Valise OBD-II"


class MainWindow(QMainWindow):
    def __init__(self, state: AppState, recipes_dir: Path | None = None) -> None:
        super().__init__()
        self.state = state
        self.setWindowTitle(APP_TITLE)
        self.resize(1180, 760)
        self.setMinimumSize(900, 620)

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # -- barre latérale
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 16, 12, 16)
        side.setSpacing(6)
        name = make_label(APP_TITLE)
        name.setObjectName("appname")
        side.addWidget(name)

        # -- pages
        self.pages: dict[str, Page] = {
            "Accueil": AccueilPage(state),
            "Défauts": DefautsPage(state),
            "Données live": LivePage(state),
            "Historique": HistoriquePage(state),
            "Fonctions constructeur": ConstructeurPage(state, recipes_dir),
        }
        self.stack = QStackedWidget()
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        for index, (label, page) in enumerate(self.pages.items()):
            self.stack.addWidget(page)
            button = QPushButton(label)
            button.setProperty("role", "nav")
            button.setCheckable(True)
            button.setCursor(Qt.PointingHandCursor)
            self.nav.addButton(button, index)
            self.nav_buttons[label] = button
            side.addWidget(button)
        side.addStretch(1)
        side.addWidget(make_label(f"Version {__version__}", "muted"))
        self.nav.idClicked.connect(self.show_page_index)
        root.addWidget(sidebar)

        # -- colonne de droite : bandeau, message, page
        right = QVBoxLayout()
        right.setSpacing(0)
        self.banner = StatusBanner()
        self.message_bar = MessageBar()
        right.addWidget(self.banner)
        right.addWidget(self.message_bar)
        right.addWidget(self.stack, 1)
        root.addLayout(right, 1)

        state.message.connect(self.message_bar.show_message)
        for signal in (state.connection_changed, state.vehicle_changed, state.vin_changed):
            signal.connect(self.refresh_banner)
        self._current = -1
        self.show_page_index(0)
        self.refresh_banner()

    # -- navigation ------------------------------------------------------------

    def show_page(self, label: str) -> None:
        self.show_page_index(list(self.pages).index(label))

    def show_page_index(self, index: int) -> None:
        pages = list(self.pages.values())
        if 0 <= self._current < len(pages) and self._current != index:
            pages[self._current].on_hide()
        self._current = index
        self.stack.setCurrentIndex(index)
        self.nav.button(index).setChecked(True)
        pages[index].on_show()

    def refresh_banner(self) -> None:
        text, level = self.state.connection_text()
        self.banner.set_connection(text, level)
        self.banner.set_vehicle(self.state.vehicle_text())
        self.banner.set_vin(self.state.vin_text())

    # -- fermeture ---------------------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 (nom imposé par Qt)
        for page in self.pages.values():
            page.on_hide()  # arrête l'interrogation en direct
        self.state.shutdown()  # attend le worker puis ferme proprement la connexion
        event.accept()


# --------------------------------------------------------------------------
# Lancement
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m valise.gui",
        description="Interface graphique de la valise de diagnostic OBD-II.",
    )
    parser.add_argument("--sim", metavar="SCENARIO",
                        help="mode simulation, sans dongle : « aucun défaut », « P0420 », « P0171 + P0300 »")
    parser.add_argument("--sim-reset", action="store_true",
                        help="restaure l'état initial du scénario de simulation")
    parser.add_argument("-p", "--profile", help="identifiant du véhicule (clio3, a3_2014, q3_2021)")
    parser.add_argument("--port", help="port COM de l'adaptateur (ex. COM4), sinon détection CH340")
    parser.add_argument("--data-dir", type=Path, default=None,
                        help="dossier des bases SQLite (défaut : $VALISE_DATA_DIR ou ./var)")
    return parser


def create_window(args: argparse.Namespace, recipes_dir: Path | None = None) -> tuple[QApplication, MainWindow]:
    """Construit l'application et la fenêtre (sans lancer la boucle d'événements)."""
    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_theme(app)
    state = AppState(
        data_dir=args.data_dir or default_data_dir(),
        sim=args.sim,
        port=args.port,
        sim_reset=args.sim_reset,
    )
    window = MainWindow(state, recipes_dir)
    if args.profile:
        state.set_profile(args.profile)
    if args.sim is not None:
        state.connect()
    return app, window


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.profile:
        try:
            load_profile(args.profile)
        except ProfileError as exc:
            print(f"Erreur : {exc}", file=sys.stderr)
            return 2
    app, window = create_window(args)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
