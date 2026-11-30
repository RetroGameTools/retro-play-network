"""Tokens, and the relay's core flow (HOST / JOIN / INCOMING / BIND) through the real server."""
import asyncio
import unittest

from helpers import ServerTest

from rpn_server import tokens

SECRET = "test-secret"


class Tokens(unittest.TestCase):
    def test_round_trip_and_tamper(self):
        t = tokens.make(SECRET, "h", 7, 60)
        self.assertEqual(tokens.check(SECRET, t, "h")[0], 7)
        self.assertIsNone(tokens.check(SECRET, t, "j"))                         # wrong kind
        self.assertIsNone(tokens.check("other", t, "h"))                        # wrong secret
        self.assertIsNone(tokens.check(SECRET, t.replace(".7.", ".8."), "h"))   # another game
        for junk in ("junk", "", None, 5, "a.b.c.d.e", "h.1.x y.9.z", "x" * 500):
            self.assertIsNone(tokens.check(SECRET, junk, "h"), junk)

    def test_expiry(self):
        t = tokens.make(SECRET, "j", 1, 60, now=1000)
        self.assertIsNotNone(tokens.check(SECRET, t, "j", now=1059))
        self.assertIsNone(tokens.check(SECRET, t, "j", now=1061))

    def test_join_and_player_tokens_share_a_nonce(self):
        n = tokens.new_nonce()
        j, p = tokens.make(SECRET, "j", 3, 60, nonce=n), tokens.make(SECRET, "p", 3, 600, nonce=n)
        self.assertEqual(tokens.check(SECRET, j, "j"), (3, n))
        self.assertEqual(tokens.check(SECRET, p, "p"), (3, n))


class RelayFlow(ServerTest):
    def test_join_and_relay_bytes_both_ways(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            (pr, pw), (lr, lw), _ = await self.player_joins(g["id"], hr, 0)
            capsule = bytes(range(82))                                   # the game's own 82-byte capsule
            await self.send_and_check(pw, lr, capsule)
            await self.send_and_check(lw, pr, capsule[::-1])
            (p2r, p2w), (l2r, l2w), _ = await self.player_joins(g["id"], hr, 1)   # a second player, slave 1
            await self.send_and_check(p2w, l2r, b"two")
            self.assertEqual(sorted(self.relay.games[g["id"]].slaves.values()), [0, 1])
        self.run_async(go)

    def test_host_machine_leaving_closes_its_links(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            (pr, pw), (lr, lw), _ = await self.player_joins(g["id"], hr, 0)
            hw.close()                                                   # the host's whole machine goes:
            lw.close()                                                   # control line and links
            self.assertEqual(await asyncio.wait_for(pr.read(), 5), b"")
        self.run_async(go)

    def test_game_ends_after_grace_when_nobody_takes_over(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            (pr, pw), (lr, lw), _ = await self.player_joins(g["id"], hr, 0)
            hw.close()                                                   # only the control line closes
            await asyncio.sleep(0.2)
            self.assertIn(g["id"], self.relay.games)                     # still waiting for a takeover
            self.assertEqual(await asyncio.wait_for(pr.read(), 5), b"")  # then the leftover links are closed
            await asyncio.sleep(0.1)
            self.assertNotIn(g["id"], self.relay.games)
        self.run_async(go)

    def test_refusals(self):
        async def go():
            for line, err in (("HOST nonsense", b"ERR bad host token\n"),
                              ("JOIN " + tokens.make(self.cfg.secret, "j", 5, 60), b"ERR host not connected\n"),
                              ("BIND 0123456789abcdef 0", b"ERR unknown link\n"),
                              ("BIND 0123456789abcdef", b"ERR bad request\n"),
                              ("HELLO", b"ERR unknown command\n"),
                              ("TAKEOVER nonsense", b"ERR not a player of this game\n"),
                              ("SWITCH nonsense 0", b"ERR not a player of this game\n")):
                r, w = await self.tcp(line)
                await self.expect(r, err)
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            r, w = await self.tcp("JOIN " + g["host_token"])            # a host token can't join
            await self.expect(r, b"ERR bad join token\n")
            j = await self.join_game(g["id"])
            jr, jw = await self.tcp("JOIN " + j["join_token"])
            link = await self.incoming(hr)
            await self.bind(link, 0)
            await self.expect(jr, b"OK\n")
            r, w = await self.tcp("JOIN " + j["join_token"])            # a join token works once
            await self.expect(r, b"ERR join token already used\n")
            r, w = await self.tcp("HOST " + g["host_token"])            # one host line per game
            await self.expect(r, b"ERR game already has a host connected\n")
        self.run_async(go)

    def test_bind_checks_the_slave_number(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            await self.player_joins(g["id"], hr, 0)
            j = await self.join_game(g["id"])
            jr, jw = await self.tcp("JOIN " + j["join_token"])
            link = await self.incoming(hr)
            for bad, err in (("7", b"ERR wrong slave number\n"), ("x", b"ERR wrong slave number\n"),
                             ("0", b"ERR slave number already linked\n")):
                r, w = await self.tcp("BIND %s %s" % (link, bad))
                await self.expect(r, err)
            await self.bind(link, 1)                                     # the link is still usable
            await self.expect(jr, b"OK\n")
        self.run_async(go)

    def test_host_that_never_binds(self):
        async def go():
            g = await self.host_game()
            hr, hw = await self.control(g["host_token"])
            j = await self.join_game(g["id"])
            r, w = await self.tcp("JOIN " + j["join_token"])
            await self.incoming(hr)                                      # the host ignores it
            await self.expect(r, b"ERR host did not answer\n")
        self.run_async(go)

    def test_closed_game_token_cannot_host(self):
        async def go():
            g = await self.host_game()
            await self.http("DELETE", "/api/v1/games/%d" % g["id"], {"host_token": g["host_token"]})
            r, w = await self.tcp("HOST " + g["host_token"])
            await self.expect(r, b"ERR bad host token\n")
        self.run_async(go)


if __name__ == "__main__":
    unittest.main()
