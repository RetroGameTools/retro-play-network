"""The double-click deployment: the built single file, run as its own process from an otherwise empty folder."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import build_single_file  # noqa: E402


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def call(port, method, path, body=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        with e:
            return e.code, json.loads(e.read())


class SingleFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = build_single_file.build(self.tmp.name)            # (no wordlist.txt beside it: embedded)
        self.lport, self.rport = free_port(), free_port()
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
                try:
                    p.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.communicate()
            for stream in (p.stdout,):
                if stream:
                    stream.close()
        self.tmp.cleanup()

    def start(self, env_file_text=None):
        if env_file_text is not None:
            with open(os.path.join(self.tmp.name, "rpn.env"), "w", encoding="utf-8") as f:
                f.write(env_file_text)
        env = dict(os.environ, RPN_NO_PAUSE="1", PYTHONIOENCODING="utf-8")
        for k in [k for k in env if k.startswith("RPN_") and k != "RPN_NO_PAUSE"]:
            del env[k]
        p = subprocess.Popen([sys.executable, self.path], cwd=self.tmp.name, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
        self.procs.append(p)
        return p

    def wait_for_lobby(self, port):
        for _ in range(100):
            try:
                return call(port, "GET", "/api/v1/info")
            except OSError:
                time.sleep(0.1)
        self.fail("the lobby never answered")

    def test_runs_with_an_env_file_and_serves(self):
        p = self.start("# my server\nRPN_SERVER_NAME=Basement LAN\nRPN_LOBBY_BIND=127.0.0.1\nRPN_RELAY_BIND=127.0.0.1\n"
                       "RPN_LOBBY_PORT=%d\nRPN_RELAY_PORT=%d\n" % (self.lport, self.rport))
        s, info = self.wait_for_lobby(self.lport)
        self.assertEqual((s, info["server_name"], info["relay_port"]), (200, "Basement LAN", self.rport))
        s, j = call(self.lport, "POST", "/api/v1/games", {"callsign": "sh1t", "name": "g", "players": 2})
        self.assertEqual(s, 400)                                       # the embedded word list is in use
        self.assertIn("isn't allowed", j["error"])
        s, g = call(self.lport, "POST", "/api/v1/games", {"callsign": "Ace", "name": "g", "players": 2})
        self.assertEqual(s, 201)
        host = socket.create_connection(("127.0.0.1", self.rport), timeout=5)
        host.sendall(("HOST %s\n" % g["host_token"]).encode())
        hf = host.makefile("rb")
        self.assertEqual(hf.readline(), b"OK\n")
        s, j = call(self.lport, "POST", "/api/v1/games/%d/join" % g["id"], {"callsign": "Ann"})
        player = socket.create_connection(("127.0.0.1", self.rport), timeout=5)
        player.sendall(("JOIN %s\n" % j["join_token"]).encode())
        link_id = hf.readline().split()[1].decode()
        link = socket.create_connection(("127.0.0.1", self.rport), timeout=5)
        link.sendall(("BIND %s 0\n" % link_id).encode())
        lf, pf = link.makefile("rb"), player.makefile("rb")
        self.assertEqual((lf.readline(), pf.readline()), (b"OK\n", b"OK\n"))
        player.sendall(b"capsule")
        self.assertEqual(lf.read(7), b"capsule")
        for f in (hf, lf, pf):
            f.close()
        for sock in (host, player, link):
            sock.close()
        p.terminate()
        out, _ = p.communicate(timeout=5)
        self.assertIn("Basement LAN", out)                             # the start-up screen
        self.assertNotIn("localhost", out)                               # (never: players need the PC's network address)
        self.assertIn("Only this PC can connect now", out)              # (the test binds to 127.0.0.1: warned)
        self.assertIn("Port      %d" % self.lport, out)
        self.assertNotIn("rpn-server-list.txt in that folder", out)
        self.assertIn("rpn.env", out)
        self.assertIn("R E T R O   P L A Y   N E T W O R K", out)      # the branded screen ...
        self.assertIn("A Retro Game Tools project", out)
        self.assertIn("Every player needs Deadlock (Unofficial) Game Tools", out)   # what players must do
        self.assertIn("Modernized Multi-Player Support", out)
        for url in ("https://github.com/retrogametools/deadlock-planetary-conquest", "https://rpn.retrogametools.com",
                    "https://github.com/retrogametools", "retro-play-network/tree/main/Deadlock%20-%20Planetary"):
            self.assertIn(url, out)                                    # ... with every link
        self.assertNotIn("\033[", out)                                 # (no colour codes when not a terminal)
        with open(self.path, encoding="utf-8") as f:
            head = f.read(3000)
        self.assertIn("https://github.com/retrogametools/deadlock-planetary-conquest", head)   # links atop the file
        self.assertIn("Requires your own copy of the game.", head)

    def test_defaults_without_an_env_file(self):
        env = dict(os.environ, RPN_NO_PAUSE="1")
        for k in [k for k in env if k.startswith("RPN_") and k != "RPN_NO_PAUSE"]:
            del env[k]
        # (the real defaults are ports 8047 / 47700 on all addresses; this only checks the name and that it starts)
        p = self.start("RPN_LOBBY_BIND=127.0.0.1\nRPN_RELAY_BIND=127.0.0.1\nRPN_LOBBY_PORT=%d\nRPN_RELAY_PORT=%d\n"
                       % (self.lport, self.rport))
        s, info = self.wait_for_lobby(self.lport)
        self.assertEqual(info["server_name"], "Deadlock Multiplayer Server")

    def test_port_in_use_gives_a_clear_message(self):
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", self.lport))
        blocker.listen(1)
        try:
            p = self.start("RPN_LOBBY_BIND=127.0.0.1\nRPN_RELAY_BIND=127.0.0.1\nRPN_LOBBY_PORT=%d\nRPN_RELAY_PORT=%d\n"
                           % (self.lport, self.rport))
            out, _ = p.communicate(timeout=20)
            self.assertEqual(p.returncode, 1)
            self.assertIn("could not start", out)
            self.assertIn("RPN_LOBBY_PORT", out)
        finally:
            blocker.close()

    def test_bad_setting_gives_a_clear_message(self):
        p = self.start("RPN_LOBBY_PORT=lots\n")
        out, _ = p.communicate(timeout=20)
        self.assertEqual(p.returncode, 2)
        self.assertIn("RPN_LOBBY_PORT must be a whole number", out)


if __name__ == "__main__":
    unittest.main()
