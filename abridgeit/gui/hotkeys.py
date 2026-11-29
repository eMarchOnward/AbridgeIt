"""System-wide hotkeys for the player while it's pinned (Windows only).

Windows' RegisterHotKey reserves a key combination for one window; Windows then sends that window
a WM_HOTKEY message whichever program is in front. The combinations are registered when the
player is pinned and released when it's unpinned or closed. Elsewhere `available()` is False and
the app simply has no global hotkeys (pinning still works).
"""
from __future__ import annotations

import sys
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, Qt
from PySide6.QtWidgets import QApplication

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x0001, 0x0002, 0x4000
MODIFIERS = {"ctrl": ("Ctrl", MOD_CONTROL), "alt": ("Alt", MOD_ALT), "ctrl+alt": ("Ctrl+Alt", MOD_CONTROL | MOD_ALT)}
# virtual key, name, the player key it stands for
KEYS = [(0x20, "Space", Qt.Key_Space), (0x25, "←", Qt.Key_Left), (0x27, "→", Qt.Key_Right),
        (0x26, "↑", Qt.Key_Up), (0x28, "↓", Qt.Key_Down)]
MEDIA = [(0xB3, "Play/Pause", Qt.Key_Space), (0xB1, "Previous track", Qt.Key_Left),
         (0xB0, "Next track", Qt.Key_Right)]


def available() -> bool:
    return sys.platform == "win32"


def unavailable_reason() -> str:
    if available():
        return ""
    return ("Global hotkeys work on Windows only; on this system the player can still be pinned on top, "
            "and its keys work while it's the active window.")


def describe(modifier: str) -> str:
    name = MODIFIERS.get(modifier, MODIFIERS["ctrl"])[0]
    return f"{name}+Space play/pause · {name}+←/→ jump · {name}+↑/↓ speed"


class GlobalHotkeys(QAbstractNativeEventFilter):
    """Registers the player's keys system-wide for one window and calls `on_key(Qt key)`."""

    def __init__(self, on_key: Callable[[int], None]):
        super().__init__()
        self.on_key = on_key
        self.hwnd = None
        self.ids: dict[int, int] = {}          # hotkey id -> Qt key
        self.failed: list[str] = []
        self._installed = False

    def register(self, hwnd: int, modifier: str, media: bool) -> list[str]:
        """Grab the keys for this window; returns the combinations another program already holds."""
        self.unregister()
        if not available():
            return []
        import ctypes
        user32 = ctypes.windll.user32
        name, mod = MODIFIERS.get(modifier, MODIFIERS["ctrl"])
        combos = [(mod, vk, f"{name}+{label}", key) for vk, label, key in KEYS]
        if media:
            combos += [(0, vk, label, key) for vk, label, key in MEDIA]
        self.hwnd, self.failed = hwnd, []
        for n, (m, vk, label, key) in enumerate(combos, start=1):
            hid = 0xA100 + n
            if user32.RegisterHotKey(ctypes.c_void_p(hwnd), hid, m | MOD_NOREPEAT, vk):
                self.ids[hid] = key
            else:
                self.failed.append(label)
        if not self._installed:
            QApplication.instance().installNativeEventFilter(self)
            self._installed = True
        return self.failed

    def unregister(self) -> None:
        if self.hwnd is not None and available():
            import ctypes
            for hid in self.ids:
                ctypes.windll.user32.UnregisterHotKey(ctypes.c_void_p(self.hwnd), hid)
        self.ids, self.hwnd = {}, None

    @property
    def active(self) -> bool:
        return bool(self.ids)

    def nativeEventFilter(self, event_type, message):
        if self.ids and bytes(event_type) == b"windows_generic_MSG":
            import ctypes.wintypes
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self.ids:
                self.on_key(self.ids[msg.wParam])
                return True, 0
        return False, 0
