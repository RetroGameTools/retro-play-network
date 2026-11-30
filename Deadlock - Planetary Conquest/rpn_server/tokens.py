"""Signed tokens: "<kind>.<game id>.<nonce>.<expiry>.<signature>". Kinds: "h" host, "j" join (one connection),
"p" player (the whole game: to take over as host or to re-link). A join token and its player token share a nonce,
which is how the relay knows which player a link belongs to."""
import hashlib
import hmac
import secrets
import time


def _sign(secret, body):
    return hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]


def new_nonce():
    return secrets.token_hex(8)


def make(secret, kind, game_id, life, now=None, nonce=None):
    expiry = int((time.time() if now is None else now) + life)
    body = "%s.%d.%s.%d" % (kind, game_id, nonce or new_nonce(), expiry)
    return body + "." + _sign(secret, body)


def check(secret, token, kind, now=None):
    """(game id, nonce) if the token is genuine, of this kind and not expired; else None."""
    if not isinstance(token, str) or len(token) > 200:
        return None
    try:
        k, gid, nonce, expiry, sig = token.split(".")
        gid, expiry = int(gid), int(expiry)
    except ValueError:
        return None
    if not nonce.isalnum():
        return None
    body = "%s.%d.%s.%d" % (k, gid, nonce, expiry)
    if k != kind or not hmac.compare_digest(sig, _sign(secret, body)):
        return None
    if expiry < (time.time() if now is None else now):
        return None
    return gid, nonce
