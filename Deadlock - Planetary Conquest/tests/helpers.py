"""Test helpers: the real server (lobby + relay in one process) on free loopback ports, plus small raw HTTP and TCP
clients that speak PROTOCOL.md the way the game's DLL will."""
import asyncio
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from rpn_server.config import Config  # noqa: E402
from rpn_server.server import run  # noqa: E402


class ServerTest(unittest.TestCase):
    """Each test's coroutine runs with a fresh server; self.lobby / self.relay are the live objects."""
    ENV = {}
    GRACE = 0.5

    def setUp(self):
        self.writers = []

    def run_async(self, coro_fn, timeout=40):
        async def wrapper():
            env = {"RPN_LOBBY_BIND": "127.0.0.1", "RPN_RELAY_BIND": "127.0.0.1", "RPN_LOBBY_PORT": "0",
                   "RPN_RELAY_PORT": "0", "RPN_JOIN_WAIT": "2"}
            env.update(self.ENV)
            self.cfg = Config(env)
            ready = asyncio.get_running_loop().create_future()

            def started(lobby, relay, lport, rport):
                self.lobby, self.relay, self.lport, self.rport = lobby, relay, lport, rport
                relay.GRACE = self.GRACE
                relay.LINE_WAIT = 0.5
                relay.SEND_WAIT = 0.5
                lobby.READ_WAIT = 0.5
                ready.set_result(None)

            task = asyncio.ensure_future(run(self.cfg, started))
            await ready
            try:
                await asyncio.wait_for(coro_fn(), timeout)
            finally:
                for w in self.writers:
                    try:
                        w.close()
                        await w.wait_closed()
                    except (ConnectionError, OSError):
                        pass
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                await asyncio.sleep(0.05)
        asyncio.run(wrapper())

    # ---- HTTP (the lobby)
    async def raw_http(self, data):
        r, w = await asyncio.open_connection("127.0.0.1", self.lport)
        self.writers.append(w)
        w.write(data)
        await w.drain()
        resp = await r.read()
        head, _, body = resp.partition(b"\r\n\r\n")
        status = int(head.split(b" ")[1])
        return status, (json.loads(body) if body else None), head.decode("latin-1")

    async def http(self, method, path, body=None, headers=None):
        payload = json.dumps(body).encode() if body is not None else b""
        extra = "".join("%s: %s\r\n" % kv for kv in (headers or {}).items())
        req = ("%s %s HTTP/1.1\r\nHost: test\r\nContent-Type: application/json\r\nContent-Length: %d\r\n%s\r\n"
               % (method, path, len(payload), extra)).encode() + payload
        status, j, _ = await self.raw_http(req)
        return status, j

    async def host_game(self, callsign="Ace", name="Test game", players=4):
        status, g = await self.http("POST", "/api/v1/games", {"callsign": callsign, "name": name, "players": players})
        self.assertEqual(status, 201, g)
        return g

    async def join_game(self, gid, callsign="Ann"):
        status, j = await self.http("POST", "/api/v1/games/%d/join" % gid, {"callsign": callsign})
        self.assertEqual(status, 200, j)
        return j

    # ---- TCP (the relay)
    async def tcp(self, line=None, data=None):
        r, w = await asyncio.open_connection("127.0.0.1", self.rport)
        self.writers.append(w)
        if line is not None:
            w.write((line + "\n").encode())
        if data is not None:
            w.write(data)
        await w.drain()
        return r, w

    async def expect(self, r, wanted):
        got = await asyncio.wait_for(r.readline(), 10)
        self.assertEqual(got, wanted)
        return got

    async def control(self, host_token):
        r, w = await self.tcp("HOST " + host_token)
        await self.expect(r, b"OK\n")
        return r, w

    async def incoming(self, host_r, slave="-"):
        """Read one INCOMING from a host's control line; return its link id."""
        words = (await asyncio.wait_for(host_r.readline(), 10)).decode().split()
        self.assertEqual((words[0], words[2]), ("INCOMING", str(slave)), words)
        return words[1]

    async def bind(self, link, slave, ok=True):
        r, w = await self.tcp("BIND %s %d" % (link, slave))
        if ok:
            await self.expect(r, b"OK\n")
        return r, w

    async def player_joins(self, gid, host_r, slave, callsign="P"):
        """A full first join: lobby join, JOIN, the host's INCOMING and BIND. Returns (player streams, host link
        streams, player_token)."""
        j = await self.join_game(gid, callsign)
        pr, pw = await self.tcp("JOIN " + j["join_token"])
        link = await self.incoming(host_r, "-")
        lr, lw = await self.bind(link, slave)
        await self.expect(pr, b"OK\n")
        return (pr, pw), (lr, lw), j["player_token"]

    async def send_and_check(self, a_w, b_r, data):
        a_w.write(data)
        await a_w.drain()
        self.assertEqual(await asyncio.wait_for(b_r.readexactly(len(data)), 10), data)
