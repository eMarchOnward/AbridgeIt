"""Create (or refresh) the AbridgeIt shortcut beside the project folder.

    uv run --with pywin32 python make_shortcut.py

The shortcut starts the app with pythonw.exe (no console window) and carries the app's taskbar identity
(System.AppUserModel.ID, the same as abridgeit/__main__.py sets), so a pinned shortcut and the running
window are one taskbar button, with AbridgeIt's icon.
"""
from pathlib import Path

import pythoncom
from win32com.propsys import propsys, pscon
from win32com.shell import shell

from abridgeit.__main__ import APP_ID

project = Path(__file__).resolve().parent
target = project / ".venv" / "Scripts" / "pythonw.exe"


def subsystem(exe: Path) -> int:
    """2 = windowless, 3 = console (from the program's PE header)."""
    data = exe.read_bytes()
    pe = int.from_bytes(data[0x3C:0x40], "little")
    return int.from_bytes(data[pe + 0x5C:pe + 0x5E], "little")


def repair_pythonw() -> None:
    """uv writes a small launcher as pythonw.exe and edits it to be windowless; when that edit is blocked
    (antivirus: "Failed to update Windows PE resources … Access is denied") it stays a console program,
    and starting the app opens a console. Python's own windowless venv launcher does the same job."""
    if subsystem(target) == 2:
        return
    home = next(line.split("=", 1)[1].strip() for line in (project / ".venv" / "pyvenv.cfg").read_text().splitlines()
                if line.startswith("home"))
    good = Path(home) / "Lib" / "venv" / "scripts" / "nt" / "pythonw.exe"
    if not good.exists() or subsystem(good) != 2:
        print("pythonw.exe opens a console, and no windowless launcher was found to replace it")
        return
    old = target.with_name("pythonw.console-launcher.exe")
    old.unlink(missing_ok=True)
    target.rename(old)                    # allowed even while the app is running from it
    target.write_bytes(good.read_bytes())
    print(f"replaced pythonw.exe (it opened a console) with {good}")


repair_pythonw()
icon = project / "abridgeit" / "gui" / "abridgeit.ico"
lnk = project.parent / "AbridgeIt.lnk"

link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
link.SetPath(str(target))
link.SetArguments("-m abridgeit")
link.SetWorkingDirectory(str(project))
link.SetIconLocation(str(icon), 0)
link.SetDescription("AbridgeIt: abridge, read and listen to books")
store = link.QueryInterface(propsys.IID_IPropertyStore)
store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID))
store.Commit()
link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(lnk), 0)
print("created", lnk)
