"""The server's window (Windows, when the server is double-clicked): the Retro Play Network logo over an arcade-style
band, the server's state, and its console output, in the Retro Game Tools look (navy-black, sun / cyan / pink).

Standard library only (tkinter), so the single-file server and the .exe need nothing else. It runs the same server as
the console (server.run) on a thread of its own and shows everything the console would print, with the banner's
headings, links and log times coloured. Started from a terminal, with its output redirected, or with --console, the
server stays a plain console program (server.want_window decides)."""
import asyncio
import base64
import logging
import os
import queue
import re
import sys
import tempfile
import threading

import tkinter as tk
from tkinter import ttk

from . import LINKS, __version__
from . import server
from .config import Config, ConfigError

ICON_B64 = None                  # (the single file sets these: the icon and the logo, embedded)
LOGO_B64 = None
ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
ICON_FILE = "retro_play_network_app_icon.ico"
LOGO_FILE = "rpn_rgt_lockup.png"    # (RPN beside "A PROJECT OF" Retro Game Tools; transparent, drawn at 2x)

BG, PANEL, LINE, SHADOW = "#0d0a1c", "#161033", "#3a2a6e", "#07050f"
FG, MUTED, SUN, ORANGE, PINK, MAGENTA, CYAN, OK = ("#ece9ff", "#a69fd0", "#ffd23f", "#ff7a3d", "#ff3d9a", "#c724b1",
                                                     "#2de2e6", "#5cf08a")
MONO, SANS = ("Consolas", 10), ("Segoe UI", 9, "bold")


class _Output:
    """sys.stdout / sys.stderr / the log while the window is open: whole lines go to the window through a queue."""
    def __init__(self, q):
        self.q, self.buf = q, ""

    def write(self, text):
        self.buf += text
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.q.put(("line", line))
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False                             # (the banner then prints plain text; the window colours it)


def _asset_bytes(b64, name):
    if b64:
        return base64.b64decode(b64)
    path = os.path.join(ASSETS, name)
    if os.path.isfile(path):
        with open(path, "rb") as f:
            return f.read()
    return None


class Button(tk.Canvas):
    """A flat arcade button with a hard drop shadow, as on the Retro Game Tools site."""
    def __init__(self, parent, text, command, face=SUN, ink=BG, shadow=MAGENTA, bg=BG, font=("Segoe UI", 10, "bold"),
                 width=150, height=40):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, cursor="hand2")
        self.command, self.face, self.ink, self.shadow = command, face, ink, shadow
        self.text, self.font, self.state, self.down = text, font, "normal", False
        self.bind("<Enter>", lambda e: self._draw(lift=True))
        self.bind("<Leave>", lambda e: self._draw())
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self._draw()

    def configure_button(self, text=None, face=None, shadow=None, state=None):
        if text is not None:
            self.text = text
        if face is not None:
            self.face = face
        if shadow is not None:
            self.shadow = shadow
        if state is not None:
            self.state = state
        self._draw()

    def _draw(self, lift=False):
        self.delete("all")
        w, h = int(self["width"]), int(self["height"])
        on = self.state == "normal"
        face, ink = (self.face, self.ink) if on else (LINE, MUTED)
        o = 3 if self.down else (-1 if lift and on else 0)
        if on and not self.down:
            self.create_rectangle(5, 5, w - 1, h - 1, fill=self.shadow, width=0)
        self.create_rectangle(1 + o, 1 + o, w - 5 + o, h - 5 + o, fill=face, width=0)
        self.create_text((w - 4) // 2 + o, (h - 4) // 2 + o, text=self.text, fill=ink, font=self.font)

    def _press(self, e):
        if self.state == "normal":
            self.down = True
            self._draw()

    def _release(self, e):
        fire = self.down and 0 <= e.x < int(self["width"]) and 0 <= e.y < int(self["height"])
        self.down = False
        self._draw(lift=True)
        if fire:
            self.command()


class Window:
    def __init__(self, script):
        self.script = script
        self.q = queue.Queue()
        self.loop = self.task = self.thread = None
        self.cfg = self.env_file = None
        self.address = ""
        self.closing = False
        self.root = tk.Tk()
        self.root.title("Retro Play Network - Multiplayer Server for Deadlock")
        self.root.configure(bg=BG)
        self.root.geometry("940x720")
        self.root.minsize(900, 480)                    # (the logo and the buttons side by side)
        self._icon()
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        out = _Output(self.q)
        sys.stdout = sys.stderr = out
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=out, force=True)

    # -- the look
    def _icon(self):
        data = _asset_bytes(ICON_B64, ICON_FILE)
        if not data or os.name != "nt":
            return
        try:
            path = os.path.join(tempfile.gettempdir(), "retro_play_network_%d.ico" % len(data))
            if not os.path.isfile(path):
                with open(path, "wb") as f:
                    f.write(data)
            self.root.iconbitmap(default=path)
        except (OSError, tk.TclError):
            pass

    def _build(self):
        head = tk.Canvas(self.root, height=204, bg=BG, highlightthickness=0)
        head.pack(fill="x")
        self.head = head
        logo = _asset_bytes(LOGO_B64, LOGO_FILE)
        self.logo = None
        if logo:
            try:
                self.logo = tk.PhotoImage(data=base64.b64encode(logo)).zoom(2)   # (crisp pixels, 2x)
            except tk.TclError:
                self.logo = None
        head.bind("<Configure>", lambda e: self._paint_head())

        right = tk.Frame(head, bg=BG)
        self.state_label = tk.Label(right, text="\u25cf  STARTING", bg=BG, fg=SUN, font=("Segoe UI", 12, "bold"))
        self.state_label.pack(anchor="e")
        self.info = tk.Label(right, text="", bg=BG, fg=MUTED, font=MONO, justify="right")
        self.info.pack(anchor="e", pady=(4, 10))
        btns = tk.Frame(right, bg=BG)
        btns.pack(anchor="e")
        self.b_copy = Button(btns, "COPY ADDRESS", self.copy_address, face=CYAN, shadow=PINK, width=140)
        self.b_copy.pack(side="left", padx=(0, 10))
        self.b_stop = Button(btns, "STOP SERVER", self.toggle, width=140)
        self.b_stop.pack(side="left")
        self.right = right

        tk.Label(self.root, text="S E R V E R   O U T P U T", bg=BG, fg=SUN, font=SANS, anchor="w").pack(
            fill="x", padx=14, pady=(10, 4))
        box = tk.Frame(self.root, bg=LINE, bd=0)
        box.pack(fill="both", expand=True, padx=14)
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("RPN.Vertical.TScrollbar", background=PANEL, troughcolor=SHADOW, bordercolor=SHADOW,
                        arrowcolor=CYAN, lightcolor=PANEL, darkcolor=PANEL)
        self.text = tk.Text(box, bg=SHADOW, fg=FG, insertbackground=FG, font=MONO, bd=0, padx=10, pady=8, wrap="word",
                            selectbackground=LINE, highlightthickness=1, highlightbackground=LINE,
                            highlightcolor=LINE, state="disabled")
        sb = ttk.Scrollbar(box, orient="vertical", command=self.text.yview, style="RPN.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        for tag, opts in {"rule": {"foreground": LINE}, "title": {"foreground": CYAN, "font": ("Consolas", 11, "bold")},
                          "brand": {"foreground": SUN}, "heading": {"foreground": SUN, "font": ("Consolas", 10, "bold")},
                          "url": {"foreground": CYAN, "underline": True}, "ok": {"foreground": OK},
                          "time": {"foreground": MUTED}, "error": {"foreground": PINK}, "dim": {"foreground": MUTED}
                          }.items():
            self.text.tag_configure(tag, **opts)

        foot = tk.Frame(self.root, bg=BG)
        foot.pack(fill="x", padx=14, pady=8)
        tk.Label(foot, text="Retro Play Network \u00b7 a Retro Game Tools project \u00b7 server v%s" % __version__,
                 bg=BG, fg=MUTED, font=MONO).pack(side="left")
        tk.Label(foot, text="Closing this window stops the server.", bg=BG, fg=MUTED, font=MONO).pack(side="right")

    def _paint_head(self):
        h, w = self.head, self.head.winfo_width()
        hh = int(h["height"])
        h.delete("bg")
        lw = (self.logo.width() if self.logo is not None else 256) + 32
        for i in range(10):                                    # a magenta glow around the logo
            r = 200 - i * 17
            shade = "#%02x%02x%02x" % (0x0d + i * 4, 0x0a + i, 0x1c + i * 4)
            h.create_oval(lw / 2 - r * 1.3, hh / 2 - r * 0.8, lw / 2 + r * 1.3, hh / 2 + r * 0.8, fill=shade, width=0,
                          tags="bg")
        h.create_rectangle(lw + 120, 0, w, hh, fill=BG, width=0, tags="bg")   # (plain behind the state and buttons)
        for y in range(2, hh, 3):                              # scanlines, on the logo side
            h.create_line(0, y, lw + 120, y, fill="#09071a", tags="bg")
        if self.logo is not None:
            h.create_image(16, (hh - self.logo.height()) // 2, image=self.logo, anchor="nw", tags="bg")
        h.create_line(0, hh - 2, w, hh - 2, fill=PINK, width=3, tags="bg")
        h.tag_lower("bg")
        h.delete("right")
        h.create_window(w - 16, hh // 2, window=self.right, anchor="e", tags="right")

    # -- output
    def _add(self, line):
        t = self.text
        t.configure(state="normal")
        stripped = line.strip()
        if stripped.startswith("====="):
            t.insert("end", line + "\n", "rule")
        elif stripped.startswith("R E T R O"):
            t.insert("end", line + "\n", "title")
        elif stripped == "A Retro Game Tools project":
            t.insert("end", line + "\n", "brand")
        elif stripped and stripped == stripped.upper() and re.match(r"^[A-Z ]+$", stripped) and line.startswith("  "):
            t.insert("end", line + "\n", "heading")
        elif ("could not start" in line or "Traceback" in line or line.startswith("ERROR") or "Only this PC" in line
              or "RPN_RELAY_BIND=0.0.0.0" in line):
            t.insert("end", line + "\n", "error")
        elif stripped.startswith("Running."):
            t.insert("end", line.replace("Press Ctrl+C to stop.", "Close this window or press Stop to stop.") + "\n", "ok")
        else:
            m = re.match(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ \S+ )(.*)$", line)
            if m:
                t.insert("end", m.group(1), "time")
                t.insert("end", m.group(2) + "\n")
            else:
                pos = 0
                for u in re.finditer(r"https?://\S+", line):
                    t.insert("end", line[pos:u.start()])
                    t.insert("end", u.group(0), "url")
                    pos = u.end()
                t.insert("end", line[pos:] + "\n")
        t.configure(state="disabled")
        t.see("end")

    def _poll(self):
        try:
            while True:
                kind, value = self.q.get_nowait()
                if kind == "line":
                    self._add(value)
                elif kind == "state":
                    self._state(*value)
        except queue.Empty:
            pass
        if not self.closing:
            self.root.after(80, self._poll)

    def _state(self, state, info=""):
        colour = {"RUNNING": OK, "STARTING": SUN, "STOPPED": ORANGE}.get(state, MUTED)
        self.state_label.configure(text="\u25cf  " + state, fg=colour)
        if info:
            self.info.configure(text=info)
        self.b_stop.configure_button(text="STOP SERVER" if state != "STOPPED" else "START SERVER",
                                     face=SUN if state != "STOPPED" else OK)
        self.b_copy.configure_button(state="normal" if self.address and state == "RUNNING" else "disabled")

    # -- the server
    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.q.put(("state", ("STARTING", "")))
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        here = server.script_folder(self.script)
        self.env_file = server.load_env_file([os.path.join(here, "rpn.env"), os.path.join(os.getcwd(), "rpn.env")])
        try:
            cfg = self.cfg = Config()
        except ConfigError as e:
            print("\nThe server could not start: %s\n(check %s)\n" % (e, self.env_file or "the RPN_* settings"))
            self.q.put(("state", ("STOPPED", "")))
            return

        def started(lobby, relay, lport, rport):
            host = server.player_address(cfg)            # (the PC's network address: what players enter)
            self.address = "%s%s : %d" % (host, cfg.base_path or "", lport)
            server.print_banner(cfg, self.env_file, lport, rport)
            info = "%s\naddress %s%s   lobby %d   relay %d" % (cfg.server_name, host, cfg.base_path or "", lport, rport)
            if server.loopback_only(cfg):
                info += "\nonly this PC can connect (RPN_LOBBY_BIND %s)" % cfg.lobby_bind
            self.q.put(("state", ("RUNNING", info)))

        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.task = self.loop.create_task(server.run(cfg, started))
        try:
            self.loop.run_until_complete(self.task)
        except asyncio.CancelledError:
            print("Stopped.")
        except OSError as e:
            print("\nThe server could not start: %s\nAnother program may already be using port %d or %d. Change "
                  "RPN_LOBBY_PORT / RPN_RELAY_PORT in rpn.env.\n" % (e, cfg.lobby_port, cfg.relay_port))
        except Exception as e:                                 # (shown, not lost: there is no console to see it)
            logging.getLogger("rpn").exception("the server stopped: %s", e)
        finally:
            try:
                self.loop.run_until_complete(self.loop.shutdown_asyncgens())
            finally:
                self.loop.close()
            self.q.put(("state", ("STOPPED", "")))

    def stop(self):
        if self.loop is not None and self.task is not None and not self.task.done():
            self.loop.call_soon_threadsafe(self.task.cancel)

    def toggle(self):
        if self.thread and self.thread.is_alive():
            self.stop()
        else:
            self.start()

    def copy_address(self):
        if self.address:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.address)
            self._add("(copied the server's address: %s)" % self.address)

    def close(self):
        self.closing = True
        self.stop()
        if self.thread is not None:
            self.thread.join(timeout=5)
        self.root.destroy()

    def run(self):
        self.root.after(80, self._poll)
        self.root.after(100, self.start)
        self.root.mainloop()


def _app_identity():
    """Windows: the taskbar shows this window under its own icon, not Python's."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("RetroGameTools.RetroPlayNetwork.Server")
        except Exception:
            pass


def main(script=None):
    _app_identity()
    server.hide_own_console()
    Window(script).run()
