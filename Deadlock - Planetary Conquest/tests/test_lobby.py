"""The lobby over real HTTP, as the DLL will call it."""
import asyncio
import json
import time
import unittest

from helpers import ServerTest

from rpn_server import tokens


def json_text(x):
    return json.dumps(x)


class Lobby(ServerTest):
    ENV = {"RPN_SERVER_NAME": "Test server"}

    def test_info(self):
        async def go():
            s, j = await self.http("GET", "/api/v1/info")
            self.assertEqual(s, 200)
            self.assertEqual((j["service"], j["protocol"], j["game"], j["server_name"], j["relay_port"]),
                             ("Retro Play Network", 1, "deadlock", "Test server", self.cfg.relay_port))
        self.run_async(go)

    def test_host_list_join_heartbeat_close(self):
        async def go():
            g = await self.host_game()
            self.assertEqual(tokens.check(self.cfg.secret, g["host_token"], "h")[0], g["id"])
            s, j = await self.http("GET", "/api/v1/games")
            self.assertEqual([(x["id"], x["name"], x["host"], x["joined"], x["players"]) for x in j["games"]],
                             [(g["id"], "Test game", "Ace", 1, 4)])
            jn = await self.join_game(g["id"])
            self.assertEqual(tokens.check(self.cfg.secret, jn["join_token"], "j")[1],
                             tokens.check(self.cfg.secret, jn["player_token"], "p")[1])
            s, j = await self.http("POST", "/api/v1/games/%d/heartbeat" % g["id"],
                                   {"host_token": g["host_token"], "joined": 4})
            self.assertEqual((s, j), (200, {"ok": True}))
            self.assertEqual((await self.http("GET", "/api/v1/games"))[1]["games"], [])     # full: off the list
            s, _ = await self.http("POST", "/api/v1/games/%d/join" % g["id"], {"callsign": "Bob"})
            self.assertEqual(s, 409)
            s, j = await self.http("DELETE", "/api/v1/games/%d" % g["id"], {"host_token": g["host_token"]})
            self.assertEqual((s, j), (200, {"ok": True}))
            s, _ = await self.http("POST", "/api/v1/games/%d/join" % g["id"], {"callsign": "Bob"})
            self.assertEqual(s, 404)
        self.run_async(go)

    def test_optional_details_are_echoed(self):
        async def go():
            s, g = await self.http("POST", "/api/v1/games", {"callsign": "Ace", "name": "big", "players": 4,
                                                             "map_width": 128, "map_height": 96, "version": 305})
            self.assertEqual(s, 201)
            plain = await self.host_game(callsign="Ann", name="plain")
            games = {x["id"]: x for x in (await self.http("GET", "/api/v1/games"))[1]["games"]}
            self.assertEqual((games[g["id"]]["map_width"], games[g["id"]]["map_height"], games[g["id"]]["version"]),
                             (128, 96, 305))
            self.assertEqual((games[plain["id"]]["map_width"], games[plain["id"]]["version"]), (None, None))
            for bad in ({"map_width": 0}, {"map_height": 256}, {"version": -1}, {"version": "305"},
                        {"map_width": True}, {"map_height": 9.5}):
                b = {"callsign": "Cy", "name": "x", "players": 2}
                b.update(bad)
                self.assertEqual((await self.http("POST", "/api/v1/games", b))[0], 400, bad)
        self.run_async(go)

    def test_game_options_and_seats(self):
        async def go():
            opts = {"victory_cities": 5, "computer_skill": "fair_fight", "random_events": True,
                    "fast_production": False, "last_player_seconds": 120, "auto_end_turn_seconds": None,
                    "racial_abilities": "Standard Abilities", "difficulty_rating": 100}
            s, g = await self.http("POST", "/api/v1/games", {"callsign": "Ace", "name": "opts", "players": 5,
                                                             "options": opts})
            self.assertEqual(s, 201, g)
            await self.http("POST", "/api/v1/games/%d/heartbeat" % g["id"], {"host_token": g["host_token"], "joined": 2})
            x = (await self.http("GET", "/api/v1/games"))[1]["games"][0]
            self.assertEqual(x["options"], opts)
            self.assertEqual((x["joined"], x["players"], x["open_seats"]), (2, 5, 3))
            for bad in ({"options": []}, {"options": {"victory_cities": 0}}, {"options": {"computer_skill": "easy"}},
                        {"options": {"random_events": "yes"}}, {"options": {"auto_end_turn_seconds": 0}},
                        {"options": {"auto_end_turn_seconds": "30"}}, {"options": {"cheats": True}},
                        {"options": {"racial_abilities": "x" * 40}}):
                b = {"callsign": "Cy", "name": "x", "players": 2}
                b.update(bad)
                self.assertEqual((await self.http("POST", "/api/v1/games", b))[0], 400, bad)
        self.run_async(go)

    def test_city_victory_can_be_switched_off(self):
        async def go():
            for opts, want in (({"city_victory": False}, {"city_victory": False, "victory_cities": None}),
                               ({"city_victory": False, "victory_cities": 5},
                                {"city_victory": False, "victory_cities": None}),
                               ({"city_victory": False, "victory_cities": None},
                                {"city_victory": False, "victory_cities": None}),
                               ({"city_victory": True, "victory_cities": 7}, {"city_victory": True, "victory_cities": 7})):
                s, g = await self.http("POST", "/api/v1/games", {"callsign": "Ace", "name": "cv", "players": 2,
                                                                 "options": opts})
                self.assertEqual(s, 201, g)
                listed = {x["id"]: x for x in (await self.http("GET", "/api/v1/games"))[1]["games"]}
                self.assertEqual(listed[g["id"]]["options"], want, opts)
                await self.http("DELETE", "/api/v1/games/%d" % g["id"], {"host_token": g["host_token"]})
            s, _ = await self.http("POST", "/api/v1/games", {"callsign": "Ace", "name": "cv", "players": 2,
                                                            "options": {"city_victory": "no"}})
            self.assertEqual(s, 400)
        self.run_async(go)

    def test_password_protected_games(self):
        async def go():
            s, g = await self.http("POST", "/api/v1/games", {"callsign": "Ace", "name": "secret", "players": 4,
                                                             "password": "tarth rules"})
            self.assertEqual(s, 201)
            x = (await self.http("GET", "/api/v1/games"))[1]["games"][0]
            self.assertIs(x["password"], True)
            self.assertNotIn("tarth", json_text(x))                          # never sent out
            url = "/api/v1/games/%d/join" % g["id"]
            self.assertEqual(await self.http("POST", url, {"callsign": "Ann"}),
                             (403, {"error": "This game needs a password."}))
            self.assertEqual(await self.http("POST", url, {"callsign": "Ann", "password": "nope"}),
                             (403, {"error": "Wrong password."}))
            s, j = await self.http("POST", url, {"callsign": "Ann", "password": "tarth rules"})
            self.assertEqual(s, 200)
            self.assertIn("player_token", j)
            for _ in range(5):                                              # five wrong guesses ...
                await self.http("POST", url, {"callsign": "Bob", "password": "guess"})
            s, j = await self.http("POST", url, {"callsign": "Bob", "password": "tarth rules"})
            self.assertEqual(s, 429)                                        # ... and even the right one waits
            self.lobby.games[g["id"]].bad_guesses.clear()
            self.assertEqual((await self.http("POST", url, {"callsign": "Bob", "password": "tarth rules"}))[0], 200)
            for bad in ("x" * 33, 5, "café"):
                s, _ = await self.http("POST", "/api/v1/games", {"callsign": "Cy", "name": "x", "players": 2,
                                                                "password": bad})
                self.assertEqual(s, 400, bad)
            open_game = await self.host_game(callsign="Dee", name="open")   # no password: anyone joins
            self.assertEqual((await self.http("POST", "/api/v1/games/%d/join" % open_game["id"],
                                              {"callsign": "Eve", "password": "ignored"}))[0], 200)
        self.run_async(go)

    def test_started_game_leaves_the_list(self):
        async def go():
            g = await self.host_game()
            await self.http("POST", "/api/v1/games/%d/heartbeat" % g["id"],
                            {"host_token": g["host_token"], "joined": 2, "started": True})
            self.assertEqual((await self.http("GET", "/api/v1/games"))[1]["games"], [])
        self.run_async(go)

    def test_only_the_host_may_heartbeat_or_close(self):
        async def go():
            g1, g2 = await self.host_game(), await self.host_game(callsign="Ann")
            s, _ = await self.http("POST", "/api/v1/games/%d/heartbeat" % g1["id"],
                                   {"host_token": g2["host_token"], "joined": 1})
            self.assertEqual(s, 403)
            s, _ = await self.http("DELETE", "/api/v1/games/%d" % g1["id"], {"host_token": "junk"})
            self.assertEqual(s, 403)
        self.run_async(go)

    def test_validation(self):
        async def go():
            bad = [{"callsign": "", "name": "x", "players": 2}, {"callsign": "a|b", "name": "x", "players": 2},
                   {"callsign": "x" * 25, "name": "x", "players": 2}, {"callsign": "Ace", "name": "x", "players": 8},
                   {"callsign": "Ace", "name": "x", "players": True},
                   {"callsign": "Ace", "name": "café", "players": 2}]
            for b in bad:
                self.assertEqual((await self.http("POST", "/api/v1/games", b))[0], 400, b)
            g = await self.host_game(callsign="  Ace  ")
            self.assertEqual(self.lobby.games[g["id"]].host, "Ace")                  # (trimmed)
        self.run_async(go)

    def test_games_per_address_limit(self):
        async def go():
            for _ in range(3):
                await self.host_game()
            s, _ = await self.http("POST", "/api/v1/games", {"callsign": "Ace", "name": "four", "players": 2})
            self.assertEqual(s, 429)
        self.run_async(go)

    def test_silent_games_expire(self):
        async def go():
            g = await self.host_game()
            self.lobby.games[g["id"]].seen = time.time() - 61
            self.assertEqual((await self.http("GET", "/api/v1/games"))[1]["games"], [])
            self.assertEqual((await self.http("POST", "/api/v1/games/%d/join" % g["id"], {"callsign": "x"}))[0], 404)
        self.run_async(go)

    def test_concurrent_requests(self):
        async def go():
            self.lobby.cfg.max_games_per_ip = 1000
            results = await asyncio.gather(*[self.http("POST", "/api/v1/games",
                                                       {"callsign": "p%d" % i, "name": "g%d" % i, "players": 2})
                                             for i in range(60)])
            self.assertEqual([s for s, _ in results], [201] * 60)
            self.assertEqual(len({j["id"] for _, j in results}), 60)
            self.assertEqual(len((await self.http("GET", "/api/v1/games"))[1]["games"]), 60)
        self.run_async(go)


class BasePath(ServerTest):
    ENV = {"RPN_BASE_PATH": "/deadlock"}

    def test_served_under_a_path_with_or_without_the_prefix(self):
        async def go():
            for path in ("/deadlock/api/v1/info", "/api/v1/info"):              # nginx may strip it or pass it on
                s, j = await self.http("GET", path)
                self.assertEqual((s, j["game"]), (200, "deadlock"), path)
            s, g = await self.http("POST", "/deadlock/api/v1/games", {"callsign": "Ace", "name": "g", "players": 2})
            self.assertEqual(s, 201)
            s, j = await self.http("GET", "/deadlock/api/v1/games?x=1")
            self.assertEqual([x["id"] for x in j["games"]], [g["id"]])
            self.assertEqual((await self.http("GET", "/deadlockx/api/v1/info"))[0], 404)
        self.run_async(go)


class BehindProxy(ServerTest):
    ENV = {"RPN_TRUST_PROXY": "1"}

    def test_real_address_from_nginx_is_used(self):
        async def go():
            for ip in ("203.0.113.5", "203.0.113.6"):
                for _ in range(3):
                    s, _ = await self.http("POST", "/api/v1/games", {"callsign": "a", "name": "g", "players": 2},
                                           headers={"X-Real-IP": ip})
                    self.assertEqual(s, 201)
                s, _ = await self.http("POST", "/api/v1/games", {"callsign": "a", "name": "g", "players": 2},
                                       headers={"X-Real-IP": ip})
                self.assertEqual(s, 429, ip)                                    # each address has its own limit
        self.run_async(go)


if __name__ == "__main__":
    unittest.main()
