import os

# Doit être défini avant tout import de Qt : les tests de l'interface tournent sans écran.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest


@pytest.fixture(autouse=True)
def wide_console(monkeypatch):
    """Évite que rich coupe les libellés en plusieurs lignes dans les assertions."""
    monkeypatch.setenv("COLUMNS", "220")
    monkeypatch.delenv("VALISE_DATA_DIR", raising=False)


@pytest.fixture
def data_dir(tmp_path):
    return tmp_path / "var"
