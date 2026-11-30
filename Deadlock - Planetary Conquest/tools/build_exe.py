"""Builds the standalone Windows program: dist/run_deadlock_rpn_multiplayer_server.exe (no Python needed to run it).

    python tools/build_exe.py [path to the Python that has PyInstaller]

It first builds the single file (tools/build_single_file.py): the plain console server into dist/, and the .exe's own
copy, which also holds the server's window, into build/work/. It then freezes that copy with PyInstaller as one windowed
.exe (no console flashes up when it's double-clicked) with the Retro Play Network icon
(assets/retro_play_network_app_icon.ico). Only the .exe has the window.
Use 32-bit Python 3.8 with PyInstaller 5.x (the default, C:\\Python38-32\\python.exe): Python 3.8 is the last that runs on
Windows 7, and a 32-bit .exe runs on both 32- and 64-bit Windows 7 to 11."""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "tools"))
import build_single_file  # noqa: E402

DEFAULT_PYTHON = r"C:\Python38-32\python.exe"
NAME = os.path.splitext(build_single_file.OUT_NAME)[0]

VERSION_FILE = """VSVersionInfo(
  ffi=FixedFileInfo(filevers=({v}, 0), prodvers=({v}, 0), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
                    date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Retro Game Tools'),
      StringStruct('FileDescription', 'Retro Play Network multiplayer server for Deadlock: Planetary Conquest'),
      StringStruct('FileVersion', '{ver}'), StringStruct('InternalName', '{name}'),
      StringStruct('LegalCopyright', 'GNU General Public License v3.0'),
      StringStruct('OriginalFilename', '{name}.exe'),
      StringStruct('ProductName', 'Retro Play Network Multiplayer Server for Deadlock'),
      StringStruct('ProductVersion', '{ver}')])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"""


def main():
    python = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PYTHON
    build_single_file.build()                    # (the plain .py for dist/)
    single = build_single_file.build(os.path.join(HERE, "build", "work", "exe_entry"), window=True)
    meta = {}
    with open(os.path.join(HERE, "rpn_server", "__init__.py"), encoding="utf-8") as f:
        exec(f.read(), meta)
    version = meta["__version__"]
    parts = [int(x) for x in version.split(".")] + [0, 0, 0]
    work = os.path.join(HERE, "build", "work")
    os.makedirs(work, exist_ok=True)
    vfile = os.path.join(work, "version.txt")
    with open(vfile, "w", encoding="utf-8") as f:
        f.write(VERSION_FILE.format(v=", ".join(str(x) for x in parts[:3]), ver=version, name=NAME))
    cmd = [python, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed", "--name", NAME,   # (windowed: no console flashes up; see server.windowless_streams)
           "--version-file", vfile, "--icon", build_single_file.ICON, "--workpath", work, "--specpath", work,
           "--distpath", os.path.join(HERE, "dist"), single]
    subprocess.check_call(cmd)
    print("built", os.path.join(HERE, "dist", NAME + ".exe"))


if __name__ == "__main__":
    main()
