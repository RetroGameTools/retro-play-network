"""Settings, from environment variables (all optional; see deploy/rpn.env.example)."""
import os
import secrets

PROTOCOL = 1


class ConfigError(ValueError):
    pass


def _int(env, key, default, lo, hi):
    raw = env.get(key, str(default))
    try:
        v = int(raw)
    except ValueError:
        raise ConfigError("%s must be a whole number (got %r)" % (key, raw))
    if not lo <= v <= hi:
        raise ConfigError("%s must be from %d to %d (got %d)" % (key, lo, hi, v))
    return v


class Config:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        # The lobby and the relay run in one process, so the token secret is made fresh at every start. Tokens die
        # with the process, as the games (kept in memory) do; a token from before a restart can never match a new game.
        self.secret = secrets.token_hex(32)
        self.server_name = env.get("RPN_SERVER_NAME", "Deadlock Multiplayer Server")[:60]
        self.motd = env.get("RPN_MOTD", "")[:500]
        self.lobby_bind = env.get("RPN_LOBBY_BIND", "0.0.0.0")
        self.lobby_port = _int(env, "RPN_LOBBY_PORT", 8047, 0, 65535)
        base = env.get("RPN_BASE_PATH", "").strip().rstrip("/")
        self.base_path = ("/" + base.lstrip("/")) if base else ""
        self.trust_proxy = env.get("RPN_TRUST_PROXY", "").lower() in ("1", "true", "yes")
        self.log_requests = env.get("RPN_LOG_REQUESTS", "").lower() in ("1", "true", "yes")
        self.relay_bind = env.get("RPN_RELAY_BIND", "0.0.0.0")
        self.relay_port = _int(env, "RPN_RELAY_PORT", 47700, 0, 65535)
        self.heartbeat = _int(env, "RPN_HEARTBEAT", 20, 1, 3600)
        self.max_games_per_ip = _int(env, "RPN_MAX_GAMES_PER_IP", 3, 1, 1000)
        self.max_games = _int(env, "RPN_MAX_GAMES", 1000, 1, 100000)
        self.host_token_life = _int(env, "RPN_HOST_TOKEN_LIFE", 24 * 3600, 60, 30 * 24 * 3600)
        self.join_token_life = _int(env, "RPN_JOIN_TOKEN_LIFE", 60, 5, 3600)
        self.join_wait = float(_int(env, "RPN_JOIN_WAIT", 15, 1, 300))
        self.max_connections = _int(env, "RPN_MAX_CONNECTIONS", 2000, 10, 100000)
        self.max_per_ip = _int(env, "RPN_MAX_PER_IP", 32, 2, 10000)
        self.max_save_bytes = _int(env, "RPN_MAX_SAVE_BYTES", 8 * 1024 * 1024, 1024, 256 * 1024 * 1024)
        self.save_memory = _int(env, "RPN_SAVE_MEMORY", 512 * 1024 * 1024, 1024, 64 * 1024 * 1024 * 1024)
        self.save_interval = float(_int(env, "RPN_SAVE_INTERVAL", 2, 0, 3600))
        self.wordlists = [x.strip() for x in env.get("RPN_WORDLIST", "").split(",") if x.strip()]
        for path in self.wordlists:
            if not os.path.isfile(path):
                raise ConfigError("RPN_WORDLIST: no such file %r" % path)
