"""Every module imports: a syntax error in a window no other test opens still stops the app from starting."""
import importlib
import os
import pkgutil

import abridgeit


def test_every_module_imports():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    failed = []
    for m in pkgutil.walk_packages(abridgeit.__path__, "abridgeit."):
        try:
            importlib.import_module(m.name)
        except SyntaxError as exc:
            failed.append(f"{m.name}: {exc}")
        except Exception:          # noqa: BLE001 - optional extras (Whisper, Kokoro…) may be missing
            pass
    assert not failed
