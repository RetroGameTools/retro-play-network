"""The relay (PROTOCOL.md, "Relay"): carries each game's bytes between its host and the players who join, so nobody
has to open a port, and follows retail's host hand-over (TAKEOVER / SWITCH). It checks the lobby's signed tokens and
keeps everything in memory. It never reads the game's bytes and never picks a new host itself."""
import asyncio
import logging
import secrets
import socket
import time

from . import tokens

log = logging.getLogger("rpn.relay")

SLAVES = range(0, 7)                             # slave k is player k + 1 (retail numbers them 0..6)


class Host:
    """One control line: the game's first host (slave None) or a player who took over (their slave number)."""

    def __init__(self, gid, writer, slave):
        self.gid, self.writer, self.slave = gid, writer, slave
        self.links = {}                          # (player writer, host writer) -> the player's slave number
        self.pending = 0


class Game:
    def __init__(self, gid):
        self.gid = gid
        self.current = None                      # the Host now in charge
        self.hosts = set()                       # every control line still open (old hosts stay until they close)
        self.slaves = {}                         # player nonce -> slave number, as the hosts reported them
        self.changed = asyncio.Event()           # (replaced each time the host changes; waiters re-check)
        self.grace = None                        # the task that ends the game if no new host takes over
        self.orphans = set()                     # links of hosts whose control line closed (they close by themselves)

    def links(self):
        return [pair for h in self.hosts for pair in h.links] + list(self.orphans)

    def signal(self):
        self.changed.set()
        self.changed = asyncio.Event()


class Pending:
    __slots__ = ("gid", "fut", "host", "nonce", "expect")

    def __init__(self, gid, fut, host, nonce, expect):
        self.gid, self.fut, self.host, self.nonce, self.expect = gid, fut, host, nonce, expect


class Relay:
    LINE_MAX = 256                               # the first line, "\n" included
    LINE_WAIT = 10.0                             # seconds a new connection has to send it
    MAX_LINKS_PER_GAME = 16                      # bound + pending, per host (the game itself allows 7 players)
    SEND_WAIT = 10.0                             # seconds to hand a line to a peer that isn't reading
    GRACE = 30.0                                 # seconds a game waits for a TAKEOVER after its host's line closes

    def __init__(self, cfg, lobby=None):
        self.cfg, self.lobby = cfg, lobby
        self.games = {}                          # game id -> Game
        self.pending = {}                        # link -> Pending
        self.used = {}                           # join-token nonce -> expiry
        self.per_ip = {}
        self.connections = 0

    # ---- helpers
    @staticmethod
    async def _close(w):
        try:
            w.close()
            await asyncio.wait_for(w.wait_closed(), 5)
        except (ConnectionError, OSError, RuntimeError, asyncio.TimeoutError):
            pass

    async def _say(self, w, text):
        """Send one line; False if the peer is gone or doesn't take it within SEND_WAIT."""
        try:
            w.write(text.encode("ascii"))
            await asyncio.wait_for(w.drain(), self.SEND_WAIT)
            return True
        except (ConnectionError, OSError, asyncio.TimeoutError):
            return False

    async def _refuse(self, w, reason):
        peer = (w.get_extra_info("peername") or ("?",))[0]
        log.info("refused %s: %s", peer, reason)  # (refusals are few; they show why a client couldn't connect)
        await self._say(w, "ERR %s\n" % reason)
        await self._close(w)

    async def _line(self, r):
        raw = await asyncio.wait_for(r.readuntil(b"\n"), self.LINE_WAIT)
        if len(raw) > self.LINE_MAX:
            raise ValueError("line too long")
        return raw.decode("ascii").strip()

    def _forget_used(self):
        now = time.time()
        for n in [n for n, exp in self.used.items() if exp < now]:
            del self.used[n]

    @staticmethod
    def _keepalive(w):
        sock = w.get_extra_info("socket")
        if sock is None:
            return
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            if hasattr(socket, "TCP_KEEPIDLE"):              # (Linux: notice dead peers within about 3 minutes)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 120)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 15)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 4)
        except OSError:
            pass

    @staticmethod
    def _slave(text):
        return int(text) if text.isdigit() and int(text) in SLAVES else None

    # ---- connections
    async def handle(self, r, w):
        ip = (w.get_extra_info("peername") or ("?",))[0]
        if self.connections >= self.cfg.max_connections:
            await self._refuse(w, "server busy")
            return
        if self.per_ip.get(ip, 0) >= self.cfg.max_per_ip:
            await self._refuse(w, "too many connections")
            return
        self.connections += 1
        self.per_ip[ip] = self.per_ip.get(ip, 0) + 1
        try:
            self._keepalive(w)
            try:
                line = await self._line(r)
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError,
                    UnicodeDecodeError, ConnectionError, OSError):
                await self._refuse(w, "bad request")
                return
            words = line.split(" ")
            cmd, args = words[0], words[1:]
            handlers = {"HOST": (self._host, 1), "JOIN": (self._join, 1), "BIND": (self._bind, 2),
                        "TAKEOVER": (self._takeover, 1), "SWITCH": (self._switch, 2)}
            if cmd not in handlers:
                await self._refuse(w, "unknown command")
                return
            fn, nargs = handlers[cmd]
            if len(args) != nargs:
                await self._refuse(w, "bad request")
                return
            await fn(r, w, *args)
        except asyncio.CancelledError:
            raise
        except Exception:                        # (one bad connection must never take the relay down)
            log.exception("connection from %s failed", ip)
            await self._close(w)
        finally:
            self.connections -= 1
            self.per_ip[ip] -= 1
            if not self.per_ip[ip]:
                del self.per_ip[ip]

    # ---- hosts
    async def _control(self, g, h, r, w, greeting):
        """Run a control line until it closes; then the game waits GRACE seconds for a takeover."""
        g.hosts.add(h)
        g.current = h
        if g.grace is not None:
            g.grace.cancel()
            g.grace = None
        g.signal()
        try:
            if await self._say(w, greeting):
                while await r.read(1024):        # (the control line carries nothing from the host; wait for its end)
                    pass
        except (ConnectionError, OSError):
            pass
        finally:
            g.hosts.discard(h)
            g.orphans.update(h.links)            # (its links stay open until they close by themselves)
            if g.current is h:
                g.current = None
                for link, p in list(self.pending.items()):
                    if p.host is h:
                        del self.pending[link]
                        if not p.fut.done():
                            p.fut.cancel()
                g.grace = asyncio.ensure_future(self._end_after_grace(g))
                g.signal()
            await self._close(w)
            log.info("game %d: a host line closed", g.gid)

    async def _end_after_grace(self, g):
        try:
            await asyncio.sleep(self.GRACE)
        except asyncio.CancelledError:
            return
        if g.current is not None:
            return
        for a, b in g.links():
            await self._close(a)
            await self._close(b)
        if self.games.get(g.gid) is g:
            del self.games[g.gid]
        log.info("game %d: ended (no host took over)", g.gid)

    async def _host(self, r, w, token):
        ok = tokens.check(self.cfg.secret, token, "h")
        if ok and self.lobby is not None:
            lg = self.lobby.games.get(ok[0])
            if lg is None or lg.host_nonce != ok[1]:
                ok = None                        # (the lobby closed the game, or a takeover replaced this token)
        if not ok:
            await self._refuse(w, "bad host token")
            return
        gid = ok[0]
        g = self.games.get(gid)
        if g is not None and g.current is not None:
            await self._refuse(w, "game already has a host connected")
            return
        if g is None:
            g = self.games[gid] = Game(gid)
        log.info("game %d: host connected", gid)
        await self._control(g, Host(gid, w, None), r, w, "OK\n")

    async def _takeover(self, r, w, token):
        ok = tokens.check(self.cfg.secret, token, "p")
        g = self.games.get(ok[0]) if ok else None
        if not ok or g is None or ok[1] not in g.slaves:
            await self._refuse(w, "not a player of this game")
            return
        gid, nonce = ok
        if g.current is not None and g.current.slave == g.slaves[nonce]:
            await self._refuse(w, "already the host")
            return
        new_token = self.lobby.take_over(gid, nonce) if self.lobby is not None else "-"
        if new_token is None:
            await self._refuse(w, "game closed")
            return
        log.info("game %d: slave %d took over as host", gid, g.slaves[nonce])
        await self._control(g, Host(gid, w, g.slaves[nonce]), r, w, "OK %s\n" % new_token)

    # ---- players
    async def _join(self, r, w, token):
        ok = tokens.check(self.cfg.secret, token, "j")
        if not ok:
            await self._refuse(w, "bad join token")
            return
        gid, nonce = ok
        self._forget_used()
        if nonce in self.used:
            await self._refuse(w, "join token already used")
            return
        self.used[nonce] = time.time() + self.cfg.join_token_life + 5
        g = self.games.get(gid)
        if g is None or g.current is None:
            await self._refuse(w, "host not connected")
            return
        await self._link(r, w, g, g.current, nonce, None)

    async def _switch(self, r, w, token, target):
        ok = tokens.check(self.cfg.secret, token, "p")
        target = self._slave(target)
        g = self.games.get(ok[0]) if ok else None
        if not ok or target is None or g is None or ok[1] not in g.slaves:
            await self._refuse(w, "not a player of this game")
            return
        mine = g.slaves[ok[1]]
        deadline = time.monotonic() + self.cfg.join_wait
        while g.current is None or g.current.slave != target:     # (the TAKEOVER may still be on its way)
            left = deadline - time.monotonic()
            if left <= 0:
                await self._refuse(w, "host did not answer")
                return
            try:
                await asyncio.wait_for(g.changed.wait(), left)
            except asyncio.TimeoutError:
                pass
        await self._link(r, w, g, g.current, ok[1], mine)

    async def _link(self, r, w, g, host, nonce, slave):
        """Ask `host` for a link for this player (slave None: a first join, the host gives the number) and pipe it."""
        if len(host.links) + host.pending >= self.MAX_LINKS_PER_GAME:
            await self._refuse(w, "game is full")
            return
        link = secrets.token_hex(8)
        fut = asyncio.get_running_loop().create_future()
        self.pending[link] = Pending(g.gid, fut, host, nonce, slave)
        host.pending += 1
        try:
            if not await self._say(host.writer, "INCOMING %s %s\n" % (link, "-" if slave is None else slave)):
                raise ConnectionError("host not reading")
            hr, hw, done, got = await asyncio.wait_for(asyncio.shield(fut), self.cfg.join_wait)
        except (asyncio.TimeoutError, asyncio.CancelledError, ConnectionError, OSError):
            self.pending.pop(link, None)
            if fut.done() and not fut.cancelled():   # (the BIND came in just as the wait ran out: release it)
                lr, lw, ldone, _ = fut.result()
                await self._close(lw)
                ldone.set()
            elif not fut.done():
                fut.cancel()
            await self._refuse(w, "host did not answer")
            return
        finally:
            host.pending -= 1
        g.slaves[nonce] = got
        pair = (w, hw)
        host.links[pair] = got
        try:
            if host not in g.hosts:
                return                           # (that host's line closed in the meantime)
            if not (await self._say(w, "OK\n") and await self._say(hw, "OK\n")):
                return
            log.info("game %d: slave %d linked", g.gid, got)
            await self._pipe_both(r, w, hr, hw)
        finally:
            host.links.pop(pair, None)
            g.orphans.discard(pair)
            await self._close(w)
            await self._close(hw)
            done.set()

    async def _bind(self, r, w, link, slave_text):
        slave = self._slave(slave_text)
        p = self.pending.get(link)
        if p is None:
            await self._refuse(w, "unknown link")
            return
        if slave is None or (p.expect is not None and slave != p.expect):
            await self._refuse(w, "wrong slave number")
            return
        if slave in p.host.links.values():
            await self._refuse(w, "slave number already linked")
            return
        del self.pending[link]
        if p.fut.done():
            await self._refuse(w, "link expired")
            return
        done = asyncio.Event()
        p.fut.set_result((r, w, done, slave))
        await done.wait()                        # (the player's side runs the pipe; this keeps the link open)

    async def _pipe_both(self, ra, wa, rb, wb):
        async def pipe(src, dst):
            try:
                while True:
                    data = await src.read(65536)
                    if not data:
                        break
                    dst.write(data)
                    await dst.drain()
            except (ConnectionError, OSError):
                pass

        t1 = asyncio.ensure_future(pipe(ra, wb))
        t2 = asyncio.ensure_future(pipe(rb, wa))
        try:
            await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (t1, t2):
                t.cancel()
            await self._close(wa)
            await self._close(wb)

    async def serve(self, host=None, port=None, started=None):
        server = await asyncio.start_server(self.handle, host or self.cfg.relay_bind,
                                            self.cfg.relay_port if port is None else port)
        if started is not None:
            started(server)
        async with server:
            await server.serve_forever()
