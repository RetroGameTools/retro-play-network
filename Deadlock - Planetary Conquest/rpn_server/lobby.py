"""The lobby (PROTOCOL.md, "Lobby"): a small JSON-over-HTTP service, built on asyncio with the standard library only.
Games live in memory; a game whose host stops sending heartbeats is dropped.

The HTTP side is deliberately minimal: one request per connection (answers carry "Connection: close"), bodies by
Content-Length only, at most 4 KB. Behind nginx it can serve under a path (see README.md)."""
import hashlib
import hmac
import json
import logging
import os
import re
import time
from urllib.parse import parse_qs

from . import censor, tokens
from .config import PROTOCOL

log = logging.getLogger("rpn.lobby")

_TEXT = re.compile(r"[\x20-\x7e]+")
REASONS = {200: "OK", 201: "Created", 204: "No Content", 304: "Not Modified", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
           405: "Method Not Allowed", 408: "Request Timeout", 409: "Conflict", 411: "Length Required",
           413: "Payload Too Large", 429: "Too Many Requests", 431: "Request Header Fields Too Large",
           500: "Internal Server Error", 501: "Not Implemented", 503: "Service Unavailable"}
LOCAL = ("127.0.0.1", "::1", "::ffff:127.0.0.1")


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def _text(body, key, limit, what, words=None):
    v = body.get(key)
    if not isinstance(v, str):
        raise Refused(400, "%s is missing." % what)
    v = v.strip()
    if not 1 <= len(v) <= limit or not _TEXT.fullmatch(v) or "|" in v:
        raise Refused(400, "%s must be 1 to %d plain characters, without '|'." % (what, limit))
    if words is not None and not words.is_clean(v):
        raise Refused(400, "%s contains a word that isn't allowed. Please choose another." % what)
    return v


def _int(body, key, lo, hi, what):
    v = body.get(key)
    if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
        raise Refused(400, "%s must be a whole number from %d to %d." % (what, lo, hi))
    return v


def _optional_int(body, key, lo, hi, what):
    return None if body.get(key) is None else _int(body, key, lo, hi, what)


# The Game Options screen (dialog 9000), as the host's DLL reports it. Every key is optional; unknown keys are refused.
SKILLS = ("hog_tied", "hindered", "fair_fight", "boosted", "supercharged", "custom")


def _options(body, words=None):
    o = body.get("options")
    if o is None:
        return None
    if not isinstance(o, dict):
        raise Refused(400, "options must be a JSON object.")
    out = {}
    for key, value in o.items():
        if key in ("random_events", "fast_production", "city_victory"):
            if not isinstance(value, bool):
                raise Refused(400, "options.%s must be true or false." % key)
            out[key] = value
        elif key in ("last_player_seconds", "auto_end_turn_seconds"):         # null: switched off
            out[key] = _optional_int(o, key, 1, 86400, "options." + key)
        elif key == "victory_cities":                                          # null: no city victory
            out[key] = _optional_int(o, key, 1, 111, "options.victory_cities")
        elif key == "difficulty_rating":
            out[key] = _int(o, key, 0, 100000, "options.difficulty_rating")
        elif key == "computer_skill":
            if value not in SKILLS:
                raise Refused(400, "options.computer_skill must be one of: %s." % ", ".join(SKILLS))
            out[key] = value
        elif key == "racial_abilities":
            out[key] = _text(o, key, 32, "options.racial_abilities", words)    # (shown to others: filtered too)
        else:
            raise Refused(400, "Unknown option: %s." % key[:40])
    if out.get("city_victory") is False:          # (city victory switched off: there's no number of cities to show)
        out["victory_cities"] = None
    return out


def _hash_password(password, salt=None):
    salt = salt or os.urandom(16)
    return salt, hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 20000)


class Binary:
    """A non-JSON answer (a saved game), with its extra headers."""

    def __init__(self, data, headers):
        self.data, self.headers = data, headers


class Game:
    __slots__ = ("id", "name", "host", "players", "joined", "started", "ip", "created", "seen", "host_nonce",
                 "callsigns", "map_width", "map_height", "version", "options", "password", "bad_guesses",
                 "spectators", "save", "save_seq", "save_turn", "save_time")

    def __init__(self, gid, name, host, players, ip, now, host_nonce):
        self.id, self.name, self.host, self.players, self.ip = gid, name, host, players, ip
        self.joined, self.started, self.created, self.seen = 1, False, now, now
        self.host_nonce = host_nonce             # the current host_token's nonce (a takeover replaces it)
        self.callsigns = {}                      # player-token nonce -> callsign, for every join
        self.map_width = self.map_height = self.version = None   # (optional details the host's DLL sends)
        self.options = None                      # the Game Options screen, as reported
        self.password = None                     # (salt, hash) when the host set a password; never sent out
        self.bad_guesses = {}                    # address -> (wrong passwords, time of the first)
        self.spectators = False                  # "Allow Spectators", fixed when the game is created
        self.save = None                         # the host's latest uploaded save (spectators fetch it)
        self.save_seq, self.save_turn, self.save_time = 0, None, 0.0


class Lobby:
    HEAD_MAX = 8192
    BODY_MAX = 4096
    READ_WAIT = 10.0

    def __init__(self, cfg, words=None):
        self.cfg = cfg
        self.words = words if words is not None else censor.Censor(cfg.wordlists)
        self.games = {}                          # id -> Game
        self.next_id = 1
        self.per_ip = {}
        self.connections = 0
        self.save_bytes = 0                      # memory held by uploaded saves, all games

    # ---- the API, independent of HTTP: call() takes a parsed request and gives (status, JSON-ready dict)
    def expire(self, now=None):
        cutoff = (time.time() if now is None else now) - self.cfg.heartbeat * 3
        for gid in [g.id for g in self.games.values() if g.seen < cutoff]:
            self._drop(gid)

    def _drop(self, gid):
        g = self.games.pop(gid, None)
        if g is not None and g.save is not None:
            self.save_bytes -= len(g.save)

    def call(self, method, path, body, ip, now=None, raw=b"", headers=None, query=""):
        now = time.time() if now is None else now
        self._raw, self._headers, self._query = raw, headers or {}, parse_qs(query or "")
        try:
            self.expire(now)
            return self._route(method, path, body, ip, now)
        except Refused as e:
            return e.status, {"error": e.message}

    @staticmethod
    def _entry(g, now):
        return {"id": g.id, "name": g.name, "host": g.host, "joined": g.joined, "players": g.players,
                "open_seats": g.players - g.joined, "age": int(now - g.created), "password": g.password is not None,
                "map_width": g.map_width, "map_height": g.map_height, "version": g.version, "options": g.options,
                "spectators": g.spectators, "started": g.started, "save_seq": g.save_seq, "save_turn": g.save_turn}

    def _route(self, method, path, body, ip, now):
        parts = [p for p in path.split("/") if p]
        if parts[:2] != ["api", "v1"] or len(parts) < 3:
            raise Refused(404, "Not found.")
        rest = parts[2:]
        if rest == ["info"]:
            self._method(method, "GET")
            return 200, {"service": "Retro Play Network", "protocol": PROTOCOL, "game": "deadlock",
                         "server_name": self.cfg.server_name, "motd": self.cfg.motd,
                         "relay_port": self.cfg.relay_port, "heartbeat": self.cfg.heartbeat}
        if rest == ["games"]:
            if method == "GET":
                ordered = sorted(self.games.values(), key=lambda g: g.created)
                return 200, {"games": [self._entry(g, now) for g in ordered if not g.started and g.joined < g.players],
                             "spectate": [self._entry(g, now) for g in ordered if g.spectators]}
            self._method(method, "POST")
            return self._host(self._body(body), ip, now)
        if rest[0] == "games" and len(rest) in (2, 3):
            gid = self._id(rest[1])
            if len(rest) == 2:
                self._method(method, "DELETE")
                b = self._body(body)
                self._host_check(gid, b)
                self._drop(gid)
                return 200, {"ok": True}
            if rest[2] == "heartbeat":
                self._method(method, "POST")
                return self._heartbeat(gid, self._body(body), now)
            if rest[2] == "join":
                self._method(method, "POST")
                return self._join(gid, self._body(body), now, ip)
            if rest[2] == "save":
                if method == "PUT":
                    return self._put_save(gid, now)
                self._method(method, "GET")
                return self._get_save(gid, ip, now)
        raise Refused(404, "Not found.")

    # ---- spectators: the host uploads its save after each turn; spectators fetch the latest
    def _put_save(self, gid, now):
        self._host_check(gid, {"host_token": self._headers.get("x-rpn-host-token")})
        g = self._game(gid)
        if not g.spectators:
            raise Refused(403, "Spectators aren't allowed in this game.")
        data = self._raw
        if not data:
            raise Refused(400, "The save is empty.")
        turn = self._headers.get("x-rpn-turn")
        if turn is not None:
            if not turn.isdigit() or int(turn) > 1000000:
                raise Refused(400, "X-RPN-Turn must be a turn number.")
            turn = int(turn)
        if g.save is not None and now - g.save_time < self.cfg.save_interval:
            raise Refused(429, "Saves are coming in too fast.")
        old = len(g.save) if g.save is not None else 0
        if self.save_bytes - old + len(data) > self.cfg.save_memory:
            raise Refused(503, "The server has no room for more saves right now.")
        self.save_bytes += len(data) - old
        g.save, g.save_turn, g.save_time, g.seen = data, turn, now, now
        g.save_seq += 1
        return 200, {"ok": True, "seq": g.save_seq}

    def _get_save(self, gid, ip, now):
        g = self._game(gid)
        if not g.spectators:
            raise Refused(403, "Spectators aren't allowed in this game.")
        self._password_check(g, {"password": self._headers.get("x-rpn-password")}, ip, now)
        if g.save is None:
            return 204, None                     # (no turn uploaded yet)
        since = self._query.get("since", [""])[0]
        if since.isdigit() and int(since) >= g.save_seq:
            return 304, None                     # (nothing newer than what the spectator has)
        head = {"X-RPN-Save-Seq": str(g.save_seq)}
        if g.save_turn is not None:
            head["X-RPN-Turn"] = str(g.save_turn)
        return 200, Binary(g.save, head)

    @staticmethod
    def _method(method, wanted):
        if method != wanted:
            raise Refused(405, "Method not allowed.")

    @staticmethod
    def _body(body):
        if not isinstance(body, dict):
            raise Refused(400, "Expected a JSON object.")
        return body

    @staticmethod
    def _id(text):
        if not text.isdigit() or len(text) > 15:
            raise Refused(404, "That game is no longer open.")
        return int(text)

    def _game(self, gid):
        g = self.games.get(gid)
        if g is None:
            raise Refused(404, "That game is no longer open.")
        return g

    def _host_check(self, gid, b):
        ok = tokens.check(self.cfg.secret, b.get("host_token"), "h")
        g = self.games.get(gid)
        if not ok or ok[0] != gid or (g is not None and ok[1] != g.host_nonce):
            raise Refused(403, "Not this game's host.")

    def take_over(self, gid, player_nonce, now=None):
        """A player becomes the game's host (relay's TAKEOVER): the host callsign and heartbeat duty move to them, and
        the old host_token stops working. Returns the new host_token, or None if the lobby no longer has the game."""
        g = self.games.get(gid)
        if g is None:
            return None
        now = time.time() if now is None else now
        nonce = tokens.new_nonce()
        g.host_nonce, g.seen = nonce, now
        g.host = g.callsigns.get(player_nonce, g.host)
        return tokens.make(self.cfg.secret, "h", gid, self.cfg.host_token_life, now, nonce)

    def _host(self, b, ip, now):
        callsign = _text(b, "callsign", 24, "The callsign", self.words)
        name = _text(b, "name", 40, "The game's name", self.words)
        players = _int(b, "players", 2, 7, "The number of players")
        map_width = _optional_int(b, "map_width", 1, 255, "map_width")      # (provisional: the drawn Join list)
        map_height = _optional_int(b, "map_height", 1, 255, "map_height")
        version = _optional_int(b, "version", 0, 65535, "version")
        options = _options(b, self.words)
        password = None
        if b.get("password") not in (None, ""):
            pw = b.get("password")
            if not isinstance(pw, str) or not 1 <= len(pw) <= 32 or not _TEXT.fullmatch(pw):
                raise Refused(400, "The password must be 1 to 32 plain characters.")
            password = _hash_password(pw)
        spectators = b.get("spectators", False)
        if not isinstance(spectators, bool):
            raise Refused(400, "spectators must be true or false.")
        if sum(1 for g in self.games.values() if g.ip == ip) >= self.cfg.max_games_per_ip:
            raise Refused(429, "Too many games hosted from this address.")
        if len(self.games) >= self.cfg.max_games:
            raise Refused(503, "The server is full; try again later.")
        gid = self.next_id
        self.next_id += 1
        nonce = tokens.new_nonce()
        g = self.games[gid] = Game(gid, name, callsign, players, ip, now, nonce)
        g.map_width, g.map_height, g.version, g.options, g.password = map_width, map_height, version, options, password
        g.spectators = spectators
        return 201, {"id": gid,
                     "host_token": tokens.make(self.cfg.secret, "h", gid, self.cfg.host_token_life, now, nonce),
                     "relay_port": self.cfg.relay_port, "heartbeat": self.cfg.heartbeat}

    def _heartbeat(self, gid, b, now):
        self._host_check(gid, b)
        g = self._game(gid)
        joined = _int(b, "joined", 1, g.players, "The joined count")
        started = b.get("started", False)
        if not isinstance(started, bool):
            raise Refused(400, "started must be true or false.")
        g.joined, g.started, g.seen = joined, started, now
        return 200, {"ok": True}

    GUESSES = 5                                  # wrong passwords allowed per address and game ...
    GUESS_WINDOW = 300.0                         # ... within this many seconds

    def _password_check(self, g, b, ip, now):
        if g.password is None:
            return
        n, first = g.bad_guesses.get(ip, (0, now))
        if now - first > self.GUESS_WINDOW:
            n, first = 0, now
        if n >= self.GUESSES:
            raise Refused(429, "Too many wrong passwords. Try again in a few minutes.")
        pw = b.get("password")
        if not isinstance(pw, str) or not pw:
            raise Refused(403, "This game needs a password.")
        salt, want = g.password
        if not hmac.compare_digest(_hash_password(pw[:64], salt)[1], want):
            g.bad_guesses[ip] = (n + 1, first)
            if len(g.bad_guesses) > 256:
                g.bad_guesses.pop(next(iter(g.bad_guesses)))
            raise Refused(403, "Wrong password.")
        g.bad_guesses.pop(ip, None)

    def _join(self, gid, b, now, ip="?"):
        callsign = _text(b, "callsign", 24, "The callsign", self.words)
        g = self._game(gid)
        if g.started or g.joined >= g.players:
            raise Refused(409, "That game is full or has started.")
        self._password_check(g, b, ip, now)
        nonce = tokens.new_nonce()                # (the join token and the player token share it)
        g.callsigns[nonce] = callsign
        if len(g.callsigns) > 64:                 # (unused joins pile up otherwise; keep the newest)
            for k in list(g.callsigns)[:-64]:
                del g.callsigns[k]
        return 200, {"join_token": tokens.make(self.cfg.secret, "j", gid, self.cfg.join_token_life, now, nonce),
                     "player_token": tokens.make(self.cfg.secret, "p", gid, self.cfg.host_token_life, now, nonce),
                     "relay_port": self.cfg.relay_port}

    # ---- HTTP
    def _client_ip(self, peer, headers):
        if self.cfg.trust_proxy and peer in LOCAL:            # (behind nginx: the address nginx saw)
            real = headers.get("x-real-ip") or headers.get("x-forwarded-for", "").split(",")[-1].strip()
            if real:
                return real[:64]
        return peer

    def _strip_base(self, path):
        base = self.cfg.base_path
        if base and (path == base or path.startswith(base + "/")):
            return path[len(base):] or "/"
        return path

    @staticmethod
    async def _respond(w, status, payload):
        lines = ["HTTP/1.1 %d %s" % (status, REASONS.get(status, "Error"))]
        if isinstance(payload, Binary):
            body = payload.data
            lines += ["Content-Type: application/octet-stream", "Content-Length: %d" % len(body)]
            lines += ["%s: %s" % kv for kv in payload.headers.items()]
        elif payload is None:                    # (204 / 304: no body)
            body = b""
        else:
            body = json.dumps(payload).encode()
            lines += ["Content-Type: application/json", "Content-Length: %d" % len(body)]
        lines += ["Cache-Control: no-store", "Connection: close", "", ""]
        try:
            w.write("\r\n".join(lines).encode("ascii") + body)
            await w.drain()
        except (ConnectionError, OSError):
            pass

    async def _read_request(self, r):
        """(method, path, headers, raw body) or a (status, message) to refuse with."""
        try:
            head = await asyncio_wait(r.readuntil(b"\r\n\r\n"), self.READ_WAIT)
        except LimitOverrun:
            return 431, "Request too large."
        if len(head) > self.HEAD_MAX:
            return 431, "Request too large."
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, version = lines[0].split(" ")
        except ValueError:
            return 400, "Bad request."
        if not version.startswith("HTTP/1."):
            return 400, "Bad request."
        headers = {}
        for line in lines[1:]:
            if not line:
                continue
            k, sep, v = line.partition(":")
            if not sep:
                return 400, "Bad request."
            headers[k.strip().lower()] = v.strip()
        if "transfer-encoding" in headers:
            return 501, "Chunked bodies are not supported; send Content-Length."
        try:
            length = int(headers.get("content-length", "0"))
        except ValueError:
            return 400, "Bad Content-Length."
        if length < 0:
            return 400, "Bad Content-Length."
        target = target.split("#", 1)[0]
        path, _, query = target.partition("?")
        method = method.upper()
        upload = method == "PUT" and path.rstrip("/").endswith("/save")      # (a saved game: larger, binary)
        if length > (self.cfg.max_save_bytes if upload else self.BODY_MAX):
            return 413, "Request too large."
        wait = self.READ_WAIT + length / 65536.0  # (allow at least 64 KB/s for an upload)
        raw = await asyncio_wait(r.readexactly(length), wait) if length else b""
        return method, path, headers, raw, query

    async def handle(self, r, w):
        peer = (w.get_extra_info("peername") or ("?",))[0]
        if self.connections >= self.cfg.max_connections or self.per_ip.get(peer, 0) >= self.cfg.max_per_ip:
            await self._respond(w, 503, {"error": "The server is busy; try again."})
            await _close(w)
            return
        self.connections += 1
        self.per_ip[peer] = self.per_ip.get(peer, 0) + 1
        try:
            try:
                req = await self._read_request(r)
            except (TimeoutErr, IncompleteRead):
                req = (408, "Request incomplete.")
            except (ConnectionError, OSError):
                return
            if len(req) == 2:
                await self._respond(w, req[0], {"error": req[1]})
                return
            method, path, headers, raw, query = req
            body = None
            if raw and not (method == "PUT" and path.rstrip("/").endswith("/save")):
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    body = None
            ip = self._client_ip(peer, headers)
            status, payload = self.call(method, self._strip_base(path), body, ip, raw=raw, headers=headers,
                                        query=query)
            if self.cfg.log_requests:            # (RPN_LOG_REQUESTS=1: one line per request, for testing)
                note = payload.get("error", "") if isinstance(payload, dict) else ""
                log.info("%s %s %s -> %d %s", ip, method, path, status, note)
            await self._respond(w, status, payload)
        except Exception:                        # (one bad request must never take the server down)
            log.exception("lobby request from %s failed", peer)
            await self._respond(w, 500, {"error": "Server error."})
        finally:
            self.connections -= 1
            self.per_ip[peer] -= 1
            if not self.per_ip[peer]:
                del self.per_ip[peer]
            await _close(w)


# (asyncio names, kept short above)
import asyncio  # noqa: E402

TimeoutErr = asyncio.TimeoutError
IncompleteRead = asyncio.IncompleteReadError
LimitOverrun = (asyncio.LimitOverrunError, ValueError)


def asyncio_wait(coro, t):
    return asyncio.wait_for(coro, t)


async def _close(w):
    try:
        w.close()
        await asyncio.wait_for(w.wait_closed(), 5)
    except (ConnectionError, OSError, RuntimeError, asyncio.TimeoutError):
        pass
