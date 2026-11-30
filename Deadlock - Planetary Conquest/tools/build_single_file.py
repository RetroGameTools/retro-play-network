"""Builds the single-file server: one Python file holding the whole server (rpn_server/*.py and wordlist.txt).

    python tools/build_single_file.py            ->  dist/run_deadlock_rpn_multiplayer_server.py

The modules are embedded as source text and loaded under their usual names, so the single file behaves exactly as
`python -m rpn_server`. Standard library only; Python 3.8 or later. It is the plain console server, with no window,
for running anywhere and for hosting behind a reverse proxy. dist/ also gets
rpn.env.example and the large Retro Play Network logo (assets/retro_play_network_logo_x8.png, as
retro_play_network_logo.png).

build(..., window=True) makes the other copy, used only to freeze the Windows .exe (tools/build_exe.py): it also holds
the server's window (rpn_server/gui.py) with the Retro Play Network icon and the window's logo embedded."""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PKG = os.path.join(HERE, "rpn_server")
ORDER = ["__init__", "config", "tokens", "censor", "lobby", "relay", "server"]   # (each after what it imports)
WINDOW_ORDER = ORDER + ["gui"]                   # (the .exe's copy: the window too)
OUT_NAME = "run_deadlock_rpn_multiplayer_server.py"
ASSETS = os.path.join(HERE, "assets")
ICON = os.path.join(ASSETS, "retro_play_network_app_icon.ico")
LOGO = os.path.join(ASSETS, "retro_play_network_logo_x8.png")     # (copied into dist/ as retro_play_network_logo.png)
WINDOW_LOGO = os.path.join(ASSETS, "rpn_rgt_lockup.png")  # (the window's: RPN, a project of Retro Game Tools; drawn at 2x)

TEMPLATE = '''#!/usr/bin/env python3
# ==========================================================================
#   R E T R O   P L A Y   N E T W O R K
#   Multiplayer server for Deadlock: Planetary Conquest, version {version}
#   A Retro Game Tools project
# ==========================================================================
#
# Unofficial community patches, modernization tools and/or asset extractors for Accolade's Deadlock: Planetary
# Conquest (1996). Requires your own copy of the game.
#
# One file, standard library only (Python 3.8 or later):
#     python {out_name}
# Settings are optional: put an rpn.env file (KEY=VALUE lines, see rpn.env.example) beside this file.
#
{links}
#
# Built from the rpn_server package by tools/build_single_file.py; edit the package, not this file.
# Licence: GNU General Public License v3.0.
import sys

if sys.version_info < (3, 8):
    print("This server needs Python 3.8 or later (this is Python %d.%d)." % sys.version_info[:2])
    try:
        input("Press Enter to close this window.")
    except Exception:
        pass
    sys.exit(1)

import types  # noqa: E402
# (Everything the embedded modules import, named here so tools that freeze this file into an .exe bundle them.)
import asyncio, ctypes, hashlib, hmac, json, logging, os, re, secrets, socket, time  # noqa: E401,E402,F401
import urllib.parse  # noqa: E401,E402,F401
{window_imports}
_SOURCES = {sources}

_WORDLIST = {wordlist}
{window_data}


def _load():
    pkg = types.ModuleType("rpn_server")
    pkg.__path__ = []
    pkg.__package__ = "rpn_server"
    pkg.__file__ = __file__
    sys.modules["rpn_server"] = pkg
    exec(compile(_SOURCES["__init__"], "rpn_server/__init__.py", "exec"), pkg.__dict__)
    for name in {order}[1:]:
        mod = types.ModuleType("rpn_server." + name)
        mod.__package__ = "rpn_server"
        mod.__file__ = __file__
        sys.modules["rpn_server." + name] = mod
        setattr(pkg, name, mod)
        exec(compile(_SOURCES[name], "rpn_server/%s.py" % name, "exec"), mod.__dict__)
        if name == "censor":
            mod.BUILTIN_WORDLIST = _WORDLIST{window_load}
    return pkg


if __name__ == "__main__":
    _load().server.main(__file__)
'''


WINDOW_IMPORTS = """import base64, queue, tempfile, threading, tkinter, tkinter.ttk  # noqa: E401,E402,F401   (the window)
"""
WINDOW_DATA = """
_ICON = %s

_LOGO = %s
"""
WINDOW_LOAD = """
        if name == "gui":
            mod.ICON_B64, mod.LOGO_B64 = _ICON, _LOGO"""


def build(out_dir=None, window=False):
    """The plain console server into out_dir (default dist/, with rpn.env.example and the logo beside it); or, with
    window=True, the copy the .exe is frozen from (only the .py, into out_dir)."""
    order = WINDOW_ORDER if window else ORDER
    sources = {}
    for name in order:
        with open(os.path.join(PKG, name + ".py"), encoding="utf-8") as f:
            sources[name] = f.read()
    with open(os.path.join(PKG, "wordlist.txt"), encoding="utf-8") as f:
        wordlist = f.read()
    window_data = ""
    if window:
        import base64
        icon = logo = ""
        if os.path.isfile(ICON):
            with open(ICON, "rb") as f:
                icon = base64.b64encode(f.read()).decode("ascii")
        if os.path.isfile(WINDOW_LOGO):
            with open(WINDOW_LOGO, "rb") as f:
                logo = base64.b64encode(f.read()).decode("ascii")
        window_data = WINDOW_DATA % (repr(icon), repr(logo))
    meta = {}
    exec(sources["__init__"], meta)              # (the package's __version__ and LINKS)
    version = meta.get("__version__", "?")
    links = "\n".join("# %s:\n#     %s" % (name, url) for name, url in meta.get("LINKS", ()))
    text = TEMPLATE.format(version=version, out_name=OUT_NAME, order=repr(order), wordlist=repr(wordlist), links=links,
                           window_imports=WINDOW_IMPORTS if window else "", window_data=window_data,
                           window_load=WINDOW_LOAD if window else "",
                           sources="{\n" + "".join("    %r: %r,\n" % (k, sources[k]) for k in order) + "}")
    out_dir = out_dir or os.path.join(HERE, "dist")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, OUT_NAME)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    if window:
        return out
    old = os.path.join(out_dir, "run_deadlock_rpn_multiplayer_server.pyw")
    if os.path.isfile(old):                      # (the earlier double-click name)
        os.remove(old)
    example = os.path.join(HERE, "deploy", "rpn.env.example")
    if os.path.isfile(example):                  # (the settings it understands, beside it)
        with open(example, encoding="utf-8") as src, open(os.path.join(out_dir, "rpn.env.example"), "w",
                                                          encoding="utf-8", newline="\n") as dst:
            dst.write(src.read())
    if os.path.isfile(LOGO):                     # (the Retro Play Network logo, beside it)
        shutil.copyfile(LOGO, os.path.join(out_dir, "retro_play_network_logo.png"))
    repo = os.path.dirname(HERE)                 # (the licence, legal notice and third-party notices travel with it)
    for name in ("LICENSE", "LEGAL.md", "THIRD_PARTY_NOTICES.md"):
        if os.path.isfile(os.path.join(repo, name)):
            shutil.copyfile(os.path.join(repo, name), os.path.join(out_dir, name))
    if os.path.isdir(os.path.join(repo, "licenses")):
        shutil.rmtree(os.path.join(out_dir, "licenses"), ignore_errors=True)
        shutil.copytree(os.path.join(repo, "licenses"), os.path.join(out_dir, "licenses"))
    return out


if __name__ == "__main__":
    path = build(sys.argv[1] if len(sys.argv) > 1 else None)
    print("built", path)
