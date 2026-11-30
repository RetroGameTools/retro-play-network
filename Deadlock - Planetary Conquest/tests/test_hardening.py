"""Abuse and edge cases: what a broken client, a slow network or a hostile peer can throw at the relay and the lobby."""
import asyncio
import os
import unittest

from helpers import ServerTest

from rpn_server import tokens
from rpn_server.config import Config, ConfigError


class ConfigChecks(unittest.TestCase):
    def test_secret_is_made_fresh_each_start(self):
        a, b = Config({}), Config({})
        self.assertNotEqual(a.secret, b.secret)
        self.assertGreaterEqual(len(a.secret), 32)

    def test_bad_numbers_are_refused(self):
        for key, value in (("RPN_RELAY_PORT", "http"), ("RPN_RELAY_PORT", "70000"), ("RPN_HEARTBEAT", "0"),
                           ("RPN_LOBBY_PORT", "-1")):
            with self.assertRaises(ConfigError, msg=key):
                Config({key: value})

    def test_base_path_is_normalised(self):
        for raw, want in (("deadlock", "/deadlock"), ("/deadlock/", "/deadlock"), ("", ""), ("/", "")):
            self.assertEqual(Config({"RPN_BASE_PATH": raw}).base_path, want, raw)


class RelayAbuse(ServerTest):
    async def still_works(self):
        g = await self.host_game(callsign="Check")
        hr, hw = await self.control(g["host_token"])
        (pr, pw), (lr, lw), _ = await self.player_joins(g["id"], hr, 0)
        await self.send_and_check(pw, lr, b"ping")

    def test_bad_first_lines(self):
        async def go():
            for data in (b"\x00\xff\xfe garbage\n", b"X" * 300 + b"\n", b"HOST " + b"a" * 400 + b"\n",
                         b"\xc3\xa9\n", b"\n", b"HOST a b c\n", b"BIND\n"):
                r, w = await self.tcp(data=data)
                self.assertTrue((await asyncio.wait_for(r.readline(), 5)).startswith(b"ERR"), data[:20])
            r, w = await self.tcp(data=b"HOST no newline and then silence")
            await self.expect(r, b"ERR bad request\n")
            r, w = await self.tcp()                                       # says nothing at all
            await self.expect(r, b"ERR bad request\n")
            r, w = await self.tcp(data=b"HO")                             # hangs up mid-line
            w.close()
            await self.still_works()
        self.run_async(go)

    def test_connection_limits(self):
        async def go():
            self.relay.cfg.max_per_ip = 4
            held = [await self.tcp() for _ in range(4)]
            await asyncio.sleep(0.05)
            r, w = await self.tcp()
            await self.expect(r, b"ERR too many connections\n")
            for _, hw in held:
                hw.close()
            await asyncio.sleep(0.7)                                      # (they time out and are released)
            self.assertEqual((self.relay.connections, self.relay.per_ip), (0, {}))
            self.relay.cfg.max_per_ip = 32
            await self.still_works()
        self.run_async(go)

    def test_links_per_game_are_capped(self):
        async def go():
            self.relay.MAX_LINKS_PER_GAME = 2
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            await self.player_joins(g["id"], hr, 0)
            await self.player_joins(g["id"], hr, 1)
            j = await self.join_game(g["id"])
            r, w = await self.tcp("JOIN " + j["join_token"])
            await self.expect(r, b"ERR game is full\n")
        self.run_async(go)

    def test_host_that_stops_reading_does_not_hang_joiners(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            hw.transport.pause_reading()                                  # its INCOMING lines pile up unread
            results = []
            for _ in range(3):
                j = await self.join_game(g["id"])
                r, w = await self.tcp("JOIN " + j["join_token"])
                results.append(await asyncio.wait_for(r.readline(), 10))
            self.assertTrue(all(x.startswith(b"ERR") for x in results), results)
            await asyncio.sleep(0.3)                                      # (the server finishes its clean-up)
            self.assertEqual(self.relay.games[g["id"]].current.pending, 0)
        self.run_async(go)

    def test_bind_arriving_after_the_wait_is_released(self):
        async def go():
            self.relay.cfg.join_wait = 1.0
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            j = await self.join_game(g["id"])
            jr, jw = await self.tcp("JOIN " + j["join_token"])
            link = await self.incoming(hr)
            await self.expect(jr, b"ERR host did not answer\n")
            r, w = await self.tcp("BIND %s 0" % link)                     # too late
            await self.expect(r, b"ERR unknown link\n")
            self.assertEqual(self.relay.pending, {})
        self.run_async(go)

    def test_a_megabyte_each_way(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            (pr, pw), (lr, lw), _ = await self.player_joins(g["id"], hr, 0)
            blob = os.urandom(1 << 20)

            async def send(w, data):
                for i in range(0, len(data), 8192):
                    w.write(data[i:i + 8192])
                    await w.drain()

            s1, s2 = asyncio.ensure_future(send(pw, blob)), asyncio.ensure_future(send(lw, blob[::-1]))
            got_host, got_player = await asyncio.gather(lr.readexactly(len(blob)), pr.readexactly(len(blob)))
            await asyncio.gather(s1, s2)
            self.assertEqual((got_host == blob, got_player == blob[::-1]), (True, True))
        self.run_async(go)

    def test_games_are_kept_apart(self):
        async def go():
            ga, gb = await self.host_game(), await self.host_game()
            ha, _ = await self.control(ga["host_token"])
            hb, _ = await self.control(gb["host_token"])
            (ja, jaw), (la, law), _ = await self.player_joins(ga["id"], ha, 0)
            (jb, jbw), (lb, lbw), _ = await self.player_joins(gb["id"], hb, 0)
            await self.send_and_check(jaw, la, b"AAAA")
            await self.send_and_check(jbw, lb, b"BBBB")
        self.run_async(go)

    def test_either_side_hanging_up_closes_the_other(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            (pr, pw), (lr, lw), _ = await self.player_joins(g["id"], hr, 0)
            pw.close()                                                    # the player quits
            self.assertEqual(await asyncio.wait_for(lr.read(), 5), b"")
            (pr, pw), (lr, lw), _ = await self.player_joins(g["id"], hr, 0)   # (slave 0 is free again)
            lw.close()                                                    # the host drops that player
            self.assertEqual(await asyncio.wait_for(pr.read(), 5), b"")
            await asyncio.sleep(0.1)
            self.assertEqual(self.relay.games[g["id"]].current.links, {})
        self.run_async(go)

    def test_host_can_come_back_after_leaving(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            hw.close()
            await asyncio.sleep(0.1)
            await self.control(g["host_token"])                           # within the grace period
        self.run_async(go)

    def test_many_players_at_once(self):
        async def go():
            g = await self.host_game(players=7)
            hr, hw = await self.control(g["host_token"])
            joins = []
            for _ in range(6):
                j = await self.join_game(g["id"])
                joins.append(await self.tcp("JOIN " + j["join_token"]))
            for slave in range(6):                                        # the host answers them in order
                link = await self.incoming(hr)
                await self.bind(link, slave)
            for jr, _ in joins:
                await self.expect(jr, b"OK\n")
        self.run_async(go)

    def test_expired_and_forged_tokens(self):
        async def go():
            g = await self.host_game()
            await self.control(g["host_token"])
            for t in (tokens.make(self.cfg.secret, "j", g["id"], -1), tokens.make("wrong", "j", g["id"], 60),
                      "j.%d.x.9999999999.zz" % g["id"], "j..." + "." * 10):
                r, w = await self.tcp("JOIN " + t)
                await self.expect(r, b"ERR bad join token\n")
        self.run_async(go)


class LobbyAbuse(ServerTest):
    def test_errors_are_always_json(self):
        async def go():
            for method, path, body in (("GET", "/nope", None), ("PUT", "/api/v1/games", None),
                                       ("GET", "/api/v1/games/abc/join", None), ("GET", "/api/v1", None),
                                       ("POST", "/api/v1/games/1/nope", {})):
                s, j = await self.http(method, path, body)
                self.assertGreaterEqual(s, 400, path)
                self.assertIn("error", j, path)
        self.run_async(go)

    def test_malformed_http(self):
        async def go():
            cases = [(b"garbage\r\n\r\n", 400), (b"GET / HTTP/2.0\r\n\r\n", 400),
                     (b"GET /api/v1/info HTTP/1.1\r\nNoColonHere\r\n\r\n", 400),
                     (b"POST /api/v1/games HTTP/1.1\r\nContent-Length: abc\r\n\r\n", 400),
                     (b"POST /api/v1/games HTTP/1.1\r\nContent-Length: -5\r\n\r\n", 400),
                     (b"POST /api/v1/games HTTP/1.1\r\nContent-Length: 99999\r\n\r\n", 413),
                     (b"POST /api/v1/games HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n", 501),
                     (b"GET /api/v1/info HTTP/1.1\r\nX-Big: " + b"a" * 10000 + b"\r\n\r\n", 431),
                     (b"POST /api/v1/games HTTP/1.1\r\nContent-Length: 10\r\n\r\nabc", 408),
                     (b"GET /api/v1/info HTTP/1.1\r\n", 408)]
            for data, want in cases:
                s, j, head = await self.raw_http(data)
                self.assertEqual(s, want, data[:50])
                self.assertIn("error", j)
                self.assertIn("Connection: close", head)
            s, j = await self.http("GET", "/api/v1/info")                 # still serving afterwards
            self.assertEqual(s, 200)
        self.run_async(go)

    def test_bad_json_bodies(self):
        async def go():
            for raw in (b"{", b"[]", b'"text"', b"null", b"42", b"\xff\xfe"):
                req = (b"POST /api/v1/games HTTP/1.1\r\nContent-Length: %d\r\n\r\n" % len(raw)) + raw
                s, j, _ = await self.raw_http(req)
                self.assertEqual(s, 400, raw)
        self.run_async(go)

    def test_huge_and_odd_ids(self):
        async def go():
            for gid in ("99999999999999999999999999", str(2 ** 63), "0", "-1", "1e5", "%20"):
                s, j = await self.http("POST", "/api/v1/games/%s/join" % gid, {"callsign": "x"})
                self.assertEqual(s, 404, gid)
        self.run_async(go)

    def test_wrong_types_everywhere(self):
        async def go():
            for b in ({"callsign": 5, "name": "g", "players": 2}, {"callsign": ["a"], "name": "g", "players": 2},
                      {"callsign": "a", "name": None, "players": 2}, {"callsign": "a", "name": "g", "players": "4"},
                      {"callsign": "a", "name": "g", "players": 4.0},
                      {"callsign": "a", "name": "g", "players": 10 ** 30},
                      {"callsign": "a\nb", "name": "g", "players": 2}, {"callsign": "a\tb", "name": "g", "players": 2},
                      {"callsign": "   ", "name": "g", "players": 2}):
                self.assertEqual((await self.http("POST", "/api/v1/games", b))[0], 400, b)
            g = await self.host_game()
            for b in ({"host_token": g["host_token"], "joined": 9}, {"host_token": g["host_token"], "joined": 0},
                      {"host_token": g["host_token"], "joined": 2, "started": "yes"},
                      {"host_token": 123, "joined": 2}, {"host_token": "x" * 1000, "joined": 2}):
                s, _ = await self.http("POST", "/api/v1/games/%d/heartbeat" % g["id"], b)
                self.assertIn(s, (400, 403), b)
        self.run_async(go)

    def test_heartbeat_for_a_closed_game(self):
        async def go():
            g = await self.host_game()
            await self.http("DELETE", "/api/v1/games/%d" % g["id"], {"host_token": g["host_token"]})
            s, _ = await self.http("POST", "/api/v1/games/%d/heartbeat" % g["id"],
                                   {"host_token": g["host_token"], "joined": 1})
            self.assertEqual(s, 404)                                      # "That game is no longer open."
        self.run_async(go)

    def test_server_wide_game_limit(self):
        async def go():
            self.lobby.cfg.max_games, self.lobby.cfg.max_games_per_ip = 5, 100
            for _ in range(5):
                await self.host_game()
            s, j = await self.http("POST", "/api/v1/games", {"callsign": "a", "name": "g", "players": 2})
            self.assertEqual(s, 503)
        self.run_async(go)

    def test_untrusted_proxy_headers_are_ignored(self):
        async def go():                                                   # (RPN_TRUST_PROXY is off here)
            for i in range(3):
                await self.http("POST", "/api/v1/games", {"callsign": "a", "name": "g", "players": 2},
                                headers={"X-Real-IP": "198.51.100.%d" % i})
            s, _ = await self.http("POST", "/api/v1/games", {"callsign": "a", "name": "g", "players": 2},
                                   headers={"X-Real-IP": "198.51.100.99"})
            self.assertEqual(s, 429)
        self.run_async(go)


if __name__ == "__main__":
    unittest.main()
