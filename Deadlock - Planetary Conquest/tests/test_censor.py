"""The obscene-word filter for callsigns and game names."""
import os
import tempfile
import unittest

from helpers import ServerTest

from rpn_server.censor import Censor
from rpn_server.config import Config, ConfigError


class Filter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = Censor()

    def test_refused(self):
        for text in ("fuck", "FUCK", "Fuck you", "shit", "big shit", "bitch", "ass", "cunt", "twat", "slut"):
            self.assertFalse(self.c.is_clean(text), text)

    def test_evasions(self):
        for text in ("f u c k", "f.u.c.k", "f-u-c-k", "fu ck", "f_u_c_k", "fuuuuuck", "sh1t", "5hit", "$hit",
                     "a55", "@ss", "b1tch", "MotherFucker123", "xXfuckXx", "fuckface", "s.h.i.t", "a s s",
                     "BULLSHIT", "sh!t", "assssss"):
            self.assertFalse(self.c.is_clean(text), text)

    def test_innocent_words_pass(self):
        for text in ("class", "Scunthorpe", "assassin", "therapist", "analyst", "Hancock", "Cockburn", "shiitake",
                     "shitake", "Bob's hit list", "grass", "bass", "scrap", "cumulus", "Penistone", "Dickens",
                     "pass the salt", "Ace", "Ace's game", "Uva Mosk invasion", "Game 1", "Massachusetts",
                     "cocktail", "Sussex", "hello", "Tarth 4ever", "x"):
            self.assertTrue(self.c.is_clean(text), text)

    def test_operators_can_extend_the_list(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "extra.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("# local additions\nzorgle\n*blarg\n")
            c = Censor([path])
            self.assertFalse(c.is_clean("Zorgle"))
            self.assertTrue(c.is_clean("zorgles"))                     # whole word only
            self.assertFalse(c.is_clean("superblargian"))              # "*" matches inside words
            self.assertFalse(c.is_clean("fuck"))                       # the shipped list still applies
            cfg = Config({"RPN_WORDLIST": path})
            self.assertEqual(cfg.wordlists, [path])
        with self.assertRaises(ConfigError):
            Config({"RPN_WORDLIST": "/no/such/file.txt"})


class LobbyRefusesBadNames(ServerTest):
    def test_host_and_join(self):
        async def go():
            for body in ({"callsign": "sh1thead", "name": "g", "players": 2},
                         {"callsign": "Ace", "name": "f u c k this", "players": 2}):
                s, j = await self.http("POST", "/api/v1/games", body)
                self.assertEqual(s, 400, body)
                self.assertIn("isn't allowed", j["error"])
            g = await self.host_game(callsign="Ace", name="Ace's game")
            s, j = await self.http("POST", "/api/v1/games/%d/join" % g["id"], {"callsign": "b1tch"})
            self.assertEqual(s, 400)
            self.assertEqual(j["error"], "The callsign contains a word that isn't allowed. Please choose another.")
            await self.join_game(g["id"], "Ann")
            s, j = await self.http("POST", "/api/v1/games", {"callsign": "Cy", "name": "g", "players": 2,
                                                            "options": {"racial_abilities": "b1tch mode"}})
            self.assertEqual(s, 400)                                       # free text shown to others is filtered
        self.run_async(go)


if __name__ == "__main__":
    unittest.main()
