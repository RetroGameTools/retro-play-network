"""Retro Play Network server for Deadlock: Planetary Conquest, in one process, standard library only.

- rpn_server.lobby: the lobby, JSON over HTTP;
- rpn_server.relay: the TCP relay that carries the games and follows retail's host hand-over;
- rpn_server.server: runs both (python -m rpn_server).
See PROTOCOL.md."""
__version__ = "0.3.0"

# Shown on the start-up screen and at the top of the single-file build.
LINKS = (
    ("Deadlock (Unofficial) Game Tools (what players need)",
     "https://github.com/retrogametools/deadlock-planetary-conquest"),
    ("This server's source code",
     "https://github.com/retrogametools/retro-play-network/tree/main/Deadlock%20-%20Planetary%20Conquest"),
    ("Retro Play Network", "https://rpn.retrogametools.com"),
    ("Retro Game Tools", "https://github.com/retrogametools"),
)
