"""Every test gets its own settings folder, so none can read or change the real settings (or make files in the
real dictionaries folder)."""
import pytest


@pytest.fixture(autouse=True)
def _own_appdata(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path_factory.mktemp("appdata")))
