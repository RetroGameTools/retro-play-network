"""Spectators: "Allow Spectators", the spectate list, the host's save after each turn, and spectators fetching it."""
import asyncio
import os
import unittest

from helpers import ServerTest


class Spectating(ServerTest):
    ENV = {"RPN_SAVE_INTERVAL": "0"}

    async def binary(self, method, path, data=b"", headers=None):
        """A raw request; returns (status, headers dict, body bytes)."""
        extra = "".join("%s: %s\r\n" % kv for kv in (headers or {}).items())
        head = ("%s %s HTTP/1.1\r\nHost: t\r\nContent-Length: %d\r\n%s\r\n" % (method, path, len(data), extra)).encode()
        r, w = await asyncio.open_connection("127.0.0.1", self.lport)
        self.writers.append(w)
        w.write(head + data)
        await w.drain()
        resp = await asyncio.wait_for(r.read(), 20)
        top, _, body = resp.partition(b"\r\n\r\n")
        lines = top.decode("latin-1").split("\r\n")
        hdrs = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:])}
        return int(lines[0].split(" ")[1]), hdrs, body

    async def host(self, **extra):
        b = {"callsign": "Ace", "name": "watch me", "players": 3}
        b.update(extra)
        s, g = await self.http("POST", "/api/v1/games", b)
        self.assertEqual(s, 201, g)
        return g

    def upload(self, g, data, turn=None, token=None):
        h = {"X-RPN-Host-Token": token or g["host_token"]}
        if turn is not None:
            h["X-RPN-Turn"] = str(turn)
        return self.binary("PUT", "/api/v1/games/%d/save" % g["id"], data, h)

    def test_spectate_list(self):
        async def go():
            watch = await self.host(spectators=True)
            plain = await self.host(callsign="Ann", name="private")
            j = (await self.http("GET", "/api/v1/games"))[1]
            self.assertEqual(sorted(x["id"] for x in j["games"]), sorted([watch["id"], plain["id"]]))
            self.assertEqual([x["id"] for x in j["spectate"]], [watch["id"]])
            self.assertIs(j["spectate"][0]["spectators"], True)
            # once started, it leaves the join list but stays spectatable
            await self.http("POST", "/api/v1/games/%d/heartbeat" % watch["id"],
                            {"host_token": watch["host_token"], "joined": 3, "started": True})
            j = (await self.http("GET", "/api/v1/games"))[1]
            self.assertEqual([x["id"] for x in j["games"]], [plain["id"]])
            self.assertEqual([(x["id"], x["started"]) for x in j["spectate"]], [(watch["id"], True)])
            s, _ = await self.http("POST", "/api/v1/games", {"callsign": "x", "name": "y", "players": 2,
                                                            "spectators": "yes"})
            self.assertEqual(s, 400)
        self.run_async(go)

    def test_upload_and_fetch_each_turn(self):
        async def go():
            g = await self.host(spectators=True)
            url = "/api/v1/games/%d/save" % g["id"]
            s, h, body = await self.binary("GET", url)
            self.assertEqual((s, body), (204, b""))                              # nothing uploaded yet
            save1 = os.urandom(300000)
            s, h, body = await self.upload(g, save1, turn=1)
            self.assertEqual(s, 200, body)
            s, h, body = await self.binary("GET", url)
            self.assertEqual((s, body == save1, h["x-rpn-save-seq"], h["x-rpn-turn"]), (200, True, "1", "1"))
            self.assertEqual(h["content-type"], "application/octet-stream")
            s, h, body = await self.binary("GET", url + "?since=1")
            self.assertEqual((s, body), (304, b""))                              # nothing newer
            save2 = os.urandom(310000)
            await self.upload(g, save2, turn=2)
            s, h, body = await self.binary("GET", url + "?since=1")
            self.assertEqual((s, body == save2, h["x-rpn-turn"]), (200, True, "2"))
            x = (await self.http("GET", "/api/v1/games"))[1]["spectate"][0]
            self.assertEqual((x["save_seq"], x["save_turn"]), (2, 2))
            self.assertEqual(self.lobby.save_bytes, len(save2))                  # only the latest is kept
        self.run_async(go)

    def test_refusals(self):
        async def go():
            g = await self.host(spectators=True)
            plain = await self.host(callsign="Ann")
            s, _, _ = await self.upload(g, b"x", token=plain["host_token"])     # another game's host
            self.assertEqual(s, 403)
            s, _, _ = await self.binary("PUT", "/api/v1/games/%d/save" % g["id"], b"x")   # no token at all
            self.assertEqual(s, 403)
            s, _, _ = await self.upload(plain, b"x")                             # spectators not allowed
            self.assertEqual(s, 403)
            s, _, body = await self.binary("GET", "/api/v1/games/%d/save" % plain["id"])
            self.assertEqual(s, 403)
            self.assertIn(b"Spectators aren't allowed", body)
            s, _, _ = await self.upload(g, b"")                                  # empty
            self.assertEqual(s, 400)
            s, _, _ = await self.upload(g, b"x", turn="soon")
            self.assertEqual(s, 400)
            s, _, _ = await self.binary("POST", "/api/v1/games/%d/save" % g["id"])
            self.assertEqual(s, 405)
        self.run_async(go)

    def test_password_protected_spectating(self):
        async def go():
            g = await self.host(spectators=True, password="watchword")
            await self.upload(g, b"SAVE", turn=1)
            url = "/api/v1/games/%d/save" % g["id"]
            s, _, body = await self.binary("GET", url)
            self.assertEqual(s, 403)
            self.assertIn(b"needs a password", body)
            s, _, _ = await self.binary("GET", url, headers={"X-RPN-Password": "nope"})
            self.assertEqual(s, 403)
            s, _, body = await self.binary("GET", url, headers={"X-RPN-Password": "watchword"})
            self.assertEqual((s, body), (200, b"SAVE"))
        self.run_async(go)

    def test_limits(self):
        async def go():
            g = await self.host(spectators=True)
            self.lobby.cfg.save_interval = 60.0
            await self.upload(g, b"one")
            s, _, _ = await self.upload(g, b"two")                               # too soon after the last
            self.assertEqual(s, 429)
            self.lobby.cfg.save_interval = 0.0
            self.lobby.cfg.save_memory = 1000
            s, _, _ = await self.upload(g, b"x" * 2000)                          # over the server's memory cap
            self.assertEqual(s, 503)
            self.lobby.cfg.save_memory = 512 * 1024 * 1024
            # over the size cap: refused from the headers alone, before any of the body is read
            head = ("PUT /api/v1/games/%d/save HTTP/1.1\r\nX-RPN-Host-Token: %s\r\nContent-Length: %d\r\n\r\n"
                    % (g["id"], g["host_token"], self.lobby.cfg.max_save_bytes + 1)).encode()
            r, w = await asyncio.open_connection("127.0.0.1", self.lport)
            self.writers.append(w)
            w.write(head)
            await w.drain()
            self.assertIn(b" 413 ", await asyncio.wait_for(r.readline(), 10))
            s, _, body = await self.upload(g, b"y" * (2 * 1024 * 1024))          # 2 MB is fine
            self.assertEqual(s, 200)
        self.run_async(go)

    def test_takeover_moves_upload_duty(self):
        async def go():
            g = await self.host(spectators=True)
            hr, hw = await self.control(g["host_token"])
            (pr, pw), (lr, lw), ptok = await self.player_joins(g["id"], hr, 0, "Ann")
            r, w = await self.tcp("TAKEOVER " + ptok)
            new_token = (await asyncio.wait_for(r.readline(), 10)).decode().split()[1]
            s, _, _ = await self.upload(g, b"old host", token=g["host_token"])
            self.assertEqual(s, 403)
            s, _, _ = await self.upload(g, b"new host", token=new_token)
            self.assertEqual(s, 200)
        self.run_async(go)

    def test_memory_is_released_when_a_game_ends(self):
        async def go():
            g = await self.host(spectators=True)
            await self.upload(g, b"z" * 5000)
            self.assertEqual(self.lobby.save_bytes, 5000)
            await self.http("DELETE", "/api/v1/games/%d" % g["id"], {"host_token": g["host_token"]})
            self.assertEqual(self.lobby.save_bytes, 0)
            g2 = await self.host(spectators=True)
            await self.upload(g2, b"z" * 7000)
            self.lobby.games[g2["id"]].seen -= 1000                             # goes silent
            self.lobby.expire()
            self.assertEqual(self.lobby.save_bytes, 0)
        self.run_async(go)


if __name__ == "__main__":
    unittest.main()
