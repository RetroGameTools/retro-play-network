"""The whole server in one process: the lobby (HTTP) and the relay (TCP), sharing memory.

Run: python -m rpn_server        (settings from RPN_* environment variables, all optional; see config.py)

On Windows, a double-clicked server opens its window (gui.py: the Retro Play Network logo and the console output);
started from a terminal, with its output redirected, or with --console, it is a plain console program."""
import asyncio
import logging
import os
import socket
import sys

from . import LINKS, __version__
from .config import Config, ConfigError
from .lobby import Lobby
from .relay import Relay

log = logging.getLogger("rpn")


async def run(cfg, started=None):
    """Serve until cancelled. `started(lobby, relay, lobby_port, relay_port)` is called once both are listening."""
    loop = asyncio.get_running_loop()
    default = loop.get_exception_handler()

    def quiet_resets(lp, context):               # (Windows: a reset peer makes asyncio's own socket shutdown complain)
        if isinstance(context.get("exception"), (ConnectionResetError, ConnectionAbortedError)):
            return
        if default is not None:
            default(lp, context)
        else:
            lp.default_exception_handler(context)

    loop.set_exception_handler(quiet_resets)
    lobby = Lobby(cfg)
    relay = Relay(cfg, lobby)
    ls = await asyncio.start_server(lobby.handle, cfg.lobby_bind, cfg.lobby_port)
    rs = await asyncio.start_server(relay.handle, cfg.relay_bind, cfg.relay_port)
    lport, rport = ls.sockets[0].getsockname()[1], rs.sockets[0].getsockname()[1]
    log.info("lobby on %s:%d%s, relay on %s:%d", cfg.lobby_bind, lport, cfg.base_path, cfg.relay_bind, rport)
    if started is not None:
        started(lobby, relay, lport, rport)

    async def sweep():                           # (drop silent games even when nobody asks the lobby anything)
        while True:
            await asyncio.sleep(cfg.heartbeat)
            lobby.expire()

    sweeper = asyncio.ensure_future(sweep())
    try:
        async with ls, rs:
            await asyncio.gather(ls.serve_forever(), rs.serve_forever())
    finally:
        sweeper.cancel()


def load_env_file(paths, env=None):
    """Settings from the first rpn.env found (KEY=VALUE lines, "#" comments). Real environment variables win."""
    env = os.environ if env is None else env
    for path in paths:
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.split("#", 1)[0].strip() if not line.lstrip().startswith("#") else ""
                    key, sep, value = line.partition("=")
                    if sep and key.strip():
                        env.setdefault(key.strip(), value.strip())
            return path
    return None


def _local_address():
    """This machine's address on its network (no packet is sent), for the start-up screen."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def loopback_only(cfg):
    """The lobby listens on this PC only (RPN_LOBBY_BIND 127.0.0.1 / ::1): other players can't reach it."""
    return cfg.lobby_bind in ("127.0.0.1", "::1", "localhost")


def player_address(cfg):
    """The address players enter: this PC's address on its network (or the one address it is bound to), never
    "localhost", which would only ever mean each player's own PC."""
    if cfg.lobby_bind not in ("", "0.0.0.0", "::") and not loopback_only(cfg):
        return cfg.lobby_bind
    return _local_address()


class _Style:
    """ANSI colours when the output is a terminal that takes them (Windows 10+ once enabled), plain text otherwise."""

    def __init__(self, stream):
        self.on = bool(getattr(stream, "isatty", lambda: False)()) and not os.environ.get("NO_COLOR")
        if self.on and os.name == "nt":
            try:                                 # (switch on the console's ANSI handling)
                import ctypes
                k = ctypes.windll.kernel32
                h = k.GetStdHandle(-11)
                mode = ctypes.c_uint32()
                if not (k.GetConsoleMode(h, ctypes.byref(mode)) and k.SetConsoleMode(h, mode.value | 0x0004)):
                    self.on = False
            except Exception:
                self.on = False

    def __call__(self, text, code):
        return "\033[%sm%s\033[0m" % (code, text) if self.on else text


def _set_title(title):
    try:
        if os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(title)
        elif sys.stdout.isatty():
            sys.stdout.write("\033]0;%s\007" % title)
    except Exception:
        pass


def _banner(cfg, env_file, lport, rport):
    s = _Style(sys.stdout)
    title, accent, brand, label, value, dim = "1;96", "96", "93", "1;97", "97", "90"
    rule = s("  " + "=" * 74, accent)
    host = player_address(cfg)
    address = host + (cfg.base_path or "")       # (behind a proxy, players use the proxy's address and path instead)
    lines = [
        "",
        rule,
        s("     R E T R O   P L A Y   N E T W O R K", title),
        s("     Multiplayer server for Deadlock: Planetary Conquest", value) + s("   v%s" % __version__, dim),
        s("     A Retro Game Tools project", brand),
        rule,
        "",
        s("  SERVER", label),
        "    Name       " + s(cfg.server_name, value),
        "    Lobby      " + s("port %d%s" % (lport, "  (under " + cfg.base_path + ")" if cfg.base_path else ""), value),
        "    Relay      " + s("port %d" % rport, value),
        "    Settings   " + s(env_file or "defaults  (put an rpn.env file beside this program to change them)", value),
        "",
        s("  FOR PLAYERS", label),
        "    Every player needs " + s("Deadlock (Unofficial) Game Tools", value) + " (link below), with their own",
        "    copy of Deadlock v1.31:",
        "      1. Download it and run " + s("Deadlock (Unofficial) Game Tools.exe", value) + ".",
        "      2. Apply the " + s("Modernized Multi-Player Support", value) + " fix to their Deadlock folder.",
        "      3. In Deadlock: Multi-Player, then Internet via Retro Play Network (RPN) Server (chosen",
        "         already). In the Join window press Manage servers... (or Manage... when hosting),",
        "         then Add, and enter:",
        "           Name      " + s(cfg.server_name, brand),
        "           Address   " + s(address, brand),
        "           Port      " + s(str(lport), brand),
        "      4. Pick this server to join or host games. The game remembers it.",
        s("    An unpatched copy of the game can't connect to this server.", dim),
    ] + ([
        s("    Only this PC can connect now: RPN_LOBBY_BIND is %s. Set RPN_LOBBY_BIND=0.0.0.0 and" % cfg.lobby_bind,
          "1;91"),
        s("    RPN_RELAY_BIND=0.0.0.0 in rpn.env so other players can.", "1;91"),
    ] if loopback_only(cfg) else []) + [
        s("    Players outside your network: use your public address or host name, and open both ports.", dim),
        "",
        s("  LINKS", label),
    ]
    for name, url in LINKS:
        lines += ["    " + name, "      " + s(url, accent)]
    lines += [
        "",
        s("  Unofficial; not affiliated with or endorsed by Accolade, Atari or any rights holder of Deadlock:", dim),
        s("  Planetary Conquest. Contains no part of the game. Trademarks belong to their respective owners.", dim),
        "",
        rule,
        "  " + s("Running.", "1;92") + "  Press Ctrl+C to stop.",
        "",
    ]
    _set_title("%s - Retro Play Network" % cfg.server_name)
    print("\n".join(lines), flush=True)


print_banner = _banner                           # (the window prints the same banner)


def local_address():
    return _local_address()


def script_folder(script=None):
    """Where rpn.env is looked for first: the .exe's own folder (not where it unpacks), or the script's."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(script or sys.argv[0] or "."))


_SHELLS = {"cmd.exe", "powershell.exe", "pwsh.exe", "bash.exe", "sh.exe", "wsl.exe", "windowsterminal.exe",
           "openconsole.exe", "far.exe", "conemu64.exe", "conemuc64.exe", "conemu.exe", "conemuc.exe"}


def _console_processes():
    """Windows: the names of the programs sharing this console (us, and a launcher or a shell)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    ids = (wintypes.DWORD * 64)()
    n = k.GetConsoleProcessList(ids, 64)
    names = []
    for pid in ids[:min(n, 64)]:
        h = k.OpenProcess(0x1000, False, pid)                  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            names.append("?")
            continue
        try:
            buf, size = ctypes.create_unicode_buffer(520), wintypes.DWORD(520)
            names.append(os.path.basename(buf.value).lower() if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
                         else "?")
        finally:
            k.CloseHandle(h)
    return names


def want_window(argv=None):
    """Only the Windows .exe has a window (rpn_server/gui.py, frozen into it): it opens when the .exe was double-clicked
    (its console is its own, output isn't redirected) and --console wasn't given; --window forces it. The Python server
    (python -m rpn_server, the single .py) is always the plain console server, for hosting behind a reverse proxy."""
    argv = sys.argv[1:] if argv is None else argv
    if not getattr(sys, "frozen", False):
        return False
    if "--console" in argv or os.environ.get("RPN_CONSOLE"):
        return False
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    if "--window" in argv:
        return True
    if os.name != "nt":
        return False
    out = sys.stdout
    if out is None:                                            # (no console at all)
        return True
    try:
        if not out.isatty():
            return False
        return not any(name in _SHELLS for name in _console_processes())
    except Exception:
        return False


def hide_own_console():
    """Windows: hide the console window that came with a double-clicked server, once its own window is open."""
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd and not any(name in _SHELLS for name in _console_processes()):
            ctypes.windll.user32.ShowWindow(hwnd, 0)             # SW_HIDE
    except Exception:
        pass


def _pause_if_double_clicked():
    """On Windows a double-clicked program's window closes at once; keep it open so the message can be read."""
    if os.name == "nt" and not os.environ.get("RPN_NO_PAUSE") and sys.stdin is not None and sys.stdin.isatty():
        try:
            input("Press Enter to close this window.")
        except (EOFError, KeyboardInterrupt):
            pass


def windowless_streams():
    """Windows programs without a console of their own (the windowed .exe; a double-clicked .pyw under pythonw) start
    with no sys.stdout. Use the output handle they were given if there is one (a launcher or a test capturing it);
    otherwise, when started from a terminal, attach to that terminal so a console server prints there. Double-clicked,
    there is neither, and the window opens."""
    if os.name != "nt" or sys.stdout is not None:
        return
    try:
        import ctypes
        import msvcrt
        k = ctypes.windll.kernel32
        k.GetStdHandle.restype = ctypes.c_void_p
        invalid = ctypes.c_void_p(-1).value

        def reopen(which):
            h = k.GetStdHandle(which)
            if not h or h == invalid:
                return None
            try:
                return open(msvcrt.open_osfhandle(h, os.O_WRONLY), "w", encoding="utf-8", errors="replace",
                            buffering=1)
            except OSError:
                return None

        out = reopen(-11)                                    # STD_OUTPUT_HANDLE
        if out is None and k.AttachConsole(-1):              # ATTACH_PARENT_PROCESS: started from a terminal
            out = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        if out is not None:
            sys.stdout = out
            sys.stderr = reopen(-12) or out                  # STD_ERROR_HANDLE
    except Exception:
        pass


def main(script=None):
    windowless_streams()
    if want_window():
        from . import gui
        return gui.main(script)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    here = script_folder(script)
    env_file = load_env_file([os.path.join(here, "rpn.env"), os.path.join(os.getcwd(), "rpn.env")])
    try:
        cfg = Config()
    except ConfigError as e:
        print("\nThe server could not start: %s\n(check %s)\n" % (e, env_file or "the RPN_* settings"))
        _pause_if_double_clicked()
        sys.exit(2)

    def started(lobby, relay, lport, rport):
        _banner(cfg, env_file, lport, rport)

    try:
        asyncio.run(run(cfg, started))
    except KeyboardInterrupt:
        print("Stopped.")
    except OSError as e:
        print("\nThe server could not start: %s\n"
              "Another program may already be using port %d or %d. Change RPN_LOBBY_PORT / RPN_RELAY_PORT in rpn.env.\n"
              % (e, cfg.lobby_port, cfg.relay_port))
        _pause_if_double_clicked()
        sys.exit(1)
