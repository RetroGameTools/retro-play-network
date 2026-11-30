"""Retail's host hand-over through the relay (PROTOCOL.md, "Host hand-over"): TAKEOVER by the new master, SWITCH by
every other slave, the old host's lines staying open, the lobby's host duties moving, and the grace period."""
import asyncio
import unittest

from helpers import ServerTest


class HostHandOver(ServerTest):
    async def game_of_four(self):
        """A host and three players on slaves 0, 1, 2. Returns everything a test needs."""
        g = await self.host_game(callsign="Host")
        hr, hw = await self.control(g["host_token"])
        players = []
        for slave, name in enumerate(("Ann", "Bob", "Cy")):
            (pr, pw), (lr, lw), ptok = await self.player_joins(g["id"], hr, slave, name)
            players.append({"r": pr, "w": pw, "lr": lr, "lw": lw, "token": ptok, "slave": slave})
        return g, (hr, hw), players

    async def take_over(self, ptoken):
        r, w = await self.tcp("TAKEOVER " + ptoken)
        line = (await asyncio.wait_for(r.readline(), 10)).decode().split()
        self.assertEqual(line[0], "OK", line)
        return r, w, line[1]

    async def switch(self, new_host_r, player, target):
        r, w = await self.tcp("SWITCH %s %d" % (player["token"], target))
        link = await self.incoming(new_host_r, player["slave"])
        lr, lw = await self.bind(link, player["slave"])
        await self.expect(r, b"OK\n")
        return (r, w), (lr, lw)

    def test_full_hand_over_like_retail(self):
        async def go():
            g, (hr, hw), (ann, bob, cy) = await self.game_of_four()
            # Ann (slave 0) is promoted: NetNewMasterSetup -> TAKEOVER
            nr, nw, new_token = await self.take_over(ann["token"])
            self.assertEqual(self.lobby.games[g["id"]].host, "Ann")           # the lobby's host moved
            # the old host's links still carry traffic (the old master must still get 0x33)
            await self.send_and_check(ann["w"], ann["lr"], b"\x33" * 82)
            await self.send_and_check(bob["lw"], bob["r"], b"old link alive")
            # Bob and Cy re-link to slave 0: NetSwitchMasters(1) -> SWITCH <token> 0
            (br, bw), (blr, blw) = await self.switch(nr, bob, 0)
            (cr, cw), (clr, clw) = await self.switch(nr, cy, 0)
            await self.send_and_check(bw, blr, b"bob to new host")
            await self.send_and_check(clw, cr, b"new host to cy")
            # heartbeat duty moved: the old host token is refused, the new one works
            s, _ = await self.http("POST", "/api/v1/games/%d/heartbeat" % g["id"],
                                   {"host_token": g["host_token"], "joined": 3, "started": True})
            self.assertEqual(s, 403)
            s, j = await self.http("POST", "/api/v1/games/%d/heartbeat" % g["id"],
                                   {"host_token": new_token, "joined": 3, "started": True})
            self.assertEqual((s, j), (200, {"ok": True}))
            r, w = await self.tcp("HOST " + g["host_token"])                 # the old token can't come back
            await self.expect(r, b"ERR bad host token\n")
            # the old master finally goes; the game carries on under Ann
            hw.close()
            await asyncio.sleep(self.GRACE + 0.3)
            self.assertIn(g["id"], self.relay.games)
            await self.send_and_check(bw, blr, b"still playing")
        self.run_async(go)

    def test_switch_can_arrive_before_the_takeover(self):
        async def go():
            g, (hr, hw), (ann, bob, cy) = await self.game_of_four()
            sr, sw = await self.tcp("SWITCH %s 0" % bob["token"])          # Bob is quicker than Ann
            await asyncio.sleep(0.2)
            nr, nw, _ = await self.take_over(ann["token"])
            link = await self.incoming(nr, bob["slave"])
            await self.bind(link, bob["slave"])
            await self.expect(sr, b"OK\n")
        self.run_async(go)

    def test_switch_to_a_host_that_never_appears(self):
        async def go():
            g, (hr, hw), (ann, bob, cy) = await self.game_of_four()
            r, w = await self.tcp("SWITCH %s 2" % bob["token"])            # nobody on slave 2 takes over
            await self.expect(r, b"ERR host did not answer\n")             # (NetSwitchMasters returns 0)
        self.run_async(go)

    def test_new_host_must_bind_the_right_slave(self):
        async def go():
            g, (hr, hw), (ann, bob, cy) = await self.game_of_four()
            nr, nw, _ = await self.take_over(ann["token"])
            sr, sw = await self.tcp("SWITCH %s 0" % bob["token"])
            link = await self.incoming(nr, bob["slave"])
            r, w = await self.tcp("BIND %s 2" % link)
            await self.expect(r, b"ERR wrong slave number\n")
            await self.bind(link, bob["slave"])
            await self.expect(sr, b"OK\n")
        self.run_async(go)

    def test_takeover_within_the_grace_period_after_the_host_left(self):
        async def go():
            g, (hr, hw), (ann, bob, cy) = await self.game_of_four()
            hw.close()                                                     # the host's line drops first
            await asyncio.sleep(0.2)
            nr, nw, _ = await self.take_over(ann["token"])                  # still in time
            await asyncio.sleep(self.GRACE + 0.3)
            self.assertIn(g["id"], self.relay.games)
            await self.switch(nr, bob, 0)
        self.run_async(go)

    def test_refused_takeovers(self):
        async def go():
            g, (hr, hw), (ann, bob, cy) = await self.game_of_four()
            other = await self.host_game(callsign="Else")
            j = await self.join_game(other["id"])                           # a player of another game
            for line in ("TAKEOVER " + j["player_token"], "TAKEOVER " + g["host_token"]):
                r, w = await self.tcp(line)
                await self.expect(r, b"ERR not a player of this game\n")
            j2 = await self.join_game(g["id"], "Lurker")                     # joined in the lobby, never linked
            r, w = await self.tcp("TAKEOVER " + j2["player_token"])
            await self.expect(r, b"ERR not a player of this game\n")
            nr, nw, _ = await self.take_over(ann["token"])
            r, w = await self.tcp("TAKEOVER " + ann["token"])               # already the host
            await self.expect(r, b"ERR already the host\n")
        self.run_async(go)

    def test_a_second_hand_over(self):
        async def go():
            g, (hr, hw), (ann, bob, cy) = await self.game_of_four()
            nr, nw, _ = await self.take_over(ann["token"])
            await self.switch(nr, bob, 0)
            await self.switch(nr, cy, 0)
            hw.close()
            nw.close()                                                     # now Ann leaves too
            mr, mw, _ = await self.take_over(bob["token"])                  # Bob (slave 1) takes over
            self.assertEqual(self.lobby.games[g["id"]].host, "Bob")
            (cr, cw), (clr, clw) = await self.switch(mr, cy, 1)
            await self.send_and_check(cw, clr, b"cy to bob")
        self.run_async(go)


if __name__ == "__main__":
    unittest.main()
