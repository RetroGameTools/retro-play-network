"""The standalone Windows program (dist/run_deadlock_rpn_multiplayer_server.exe), run as a real program from a copy in
an otherwise empty folder. Skipped when the .exe hasn't been built (python tools/build_exe.py) or off Windows."""
import json
import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "dist", "run_deadlock_rpn_multiplayer_server.exe")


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


@unittest.skipUnless(os.name == "nt" and os.path.isfile(EXE), "the .exe isn't built (python tools/build_exe.py)")
class StandaloneExe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.exe = os.path.join(self.tmp.name, os.path.basename(EXE))
        shutil.copy2(EXE, self.exe)
        self.lport, self.rport = free_port(), free_port()
        self.proc = None

    def stop(self):
        """End the .exe and its child. (A one-file .exe is a small launcher plus the real program as a child; ending
        only the launcher would leave the child running and holding the output pipe.)"""
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        out, _ = self.proc.communicate(timeout=30)
        return out

    def tearDown(self):
        if self.proc is not None and self.proc.returncode is None:
            self.stop()
        for _ in range(20):                      # (Windows: the .exe stays locked a moment after it ends)
            try:
                self.tmp.cleanup()
                break
            except OSError:
                time.sleep(0.25)

    def start(self, env_text):
        with open(os.path.join(self.tmp.name, "rpn.env"), "w", encoding="utf-8") as f:
            f.write(env_text)
        env = {k: v for k, v in os.environ.items() if not k.startswith("RPN_")}
        env["RPN_NO_PAUSE"] = "1"
        self.proc = subprocess.Popen([self.exe], cwd=os.path.expanduser("~"), env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")

    def wait_for_lobby(self):
        deadline = time.time() + 90                  # (a first launch may be held up by an antivirus scan)
        while time.time() < deadline:
            if self.proc.poll() is not None:
                self.fail("the .exe ended early: %s" % self.stop())
            try:
                return call(self.lport, "GET", "/api/v1/info")
            except OSError:
                time.sleep(0.25)
        self.fail("the lobby never answered")

    def test_runs_without_python_and_serves(self):
        # (started from another folder: rpn.env must be found beside the .exe, not in the current folder)
        self.start("RPN_SERVER_NAME=Exe Test\nRPN_LOBBY_BIND=127.0.0.1\nRPN_RELAY_BIND=127.0.0.1\n"
                   "RPN_LOBBY_PORT=%d\nRPN_RELAY_PORT=%d\n" % (self.lport, self.rport))
        s, info = self.wait_for_lobby()
        self.assertEqual((s, info["server_name"], info["relay_port"]), (200, "Exe Test", self.rport))
        s, j = call(self.lport, "POST", "/api/v1/games", {"callsign": "b1tch", "name": "g", "players": 2})
        self.assertEqual(s, 400)                                   # the embedded word list
        s, g = call(self.lport, "POST", "/api/v1/games", {"callsign": "Ace", "name": "g", "players": 2})
        host = socket.create_connection(("127.0.0.1", self.rport), timeout=5)
        host.sendall(("HOST %s\n" % g["host_token"]).encode())
        hf = host.makefile("rb")
        self.assertEqual(hf.readline(), b"OK\n")
        s, jn = call(self.lport, "POST", "/api/v1/games/%d/join" % g["id"], {"callsign": "Ann"})
        player = socket.create_connection(("127.0.0.1", self.rport), timeout=5)
        player.sendall(("JOIN %s\n" % jn["join_token"]).encode())
        link_id = hf.readline().split()[1].decode()
        link = socket.create_connection(("127.0.0.1", self.rport), timeout=5)
        link.sendall(("BIND %s 0\n" % link_id).encode())
        lf, pf = link.makefile("rb"), player.makefile("rb")
        self.assertEqual((lf.readline(), pf.readline()), (b"OK\n", b"OK\n"))
        player.sendall(bytes(range(82)))
        self.assertEqual(lf.read(82), bytes(range(82)))
        for f in (hf, lf, pf):
            f.close()
        for sock in (host, player, link):
            sock.close()
        out = self.stop()
        self.assertIn("R E T R O   P L A Y   N E T W O R K", out)
        self.assertNotIn("localhost", out)                               # (never: players need the PC's network address)
        self.assertIn("Only this PC can connect now", out)              # (the test binds to 127.0.0.1: warned)
        self.assertIn("Port      %d" % self.lport, out)
        self.assertIn(os.path.join(self.tmp.name, "rpn.env"), out)   # (the settings file beside the .exe)
        self.assertIn("Modernized Multi-Player Support", out)


if __name__ == "__main__":
    unittest.main()
