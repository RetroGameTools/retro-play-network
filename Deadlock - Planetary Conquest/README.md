# Retro Play Network Multiplayer Server for Deadlock: Planetary Conquest

> Unofficial community patches, modernization tools and/or asset extractors for Accolade's Deadlock: Planetary Conquest
> (1996). Requires your own copy of the game.

The Retro Play Network server for Deadlock: Planetary Conquest v1.31, from Retro Game Tools. It lists open games and
relays each game between its players, so nobody needs to open a port. If the host leaves or crashes, the game passes
to the next player. Anyone can run one, for friends, a club or the public.

Every player needs [Deadlock (Unofficial) Game Tools](https://github.com/retrogametools/deadlock-planetary-conquest)
with the **Modernized Multi-Player Support** fix applied to their copy of the game.

## Running a server
Both are on the [releases page](https://github.com/retrogametools/retro-play-network/releases):
- **Windows, no Python needed:** `run_deadlock_rpn_multiplayer_server.exe`. Double-click it to open the server window.
  Runs on Windows 7 to 11.
- **Any system with Python 3.8 or later:** `python run_deadlock_rpn_multiplayer_server.py` runs the console server
  (`python3` on Linux and macOS).

The server shows its name, its two ports and what players enter. Allow it through the firewall on the networks
players use. For players outside your network, forward both ports to the server: the lobby (8047) and the relay
(47700).

**Settings** are optional: copy `rpn.env.example` to `rpn.env` beside the server and change what you need, such as the
name, a message of the day, ports, limits or extra words for the name filter. Games are kept in memory; restarting the
server clears the game list.

## Adding the server in the game
1. In Deadlock, choose Multi-Player; **Internet via Retro Play Network (RPN) Server** is selected.
2. In the Join window, press **Manage servers...** (or **Manage...** when hosting), then **Add**.
3. Enter a Name, the Address (plus a path if the server runs under one) and the Port (the lobby port, 8047 by
   default).

## Screenshots

<p align="center"><img src="docs/screenshots/6-multiplayer-server-window.png" alt="Run your own server: the server window shows the address and ports players enter"><br><em>Run your own server: the server window shows the address and ports players enter.</em></p>

<p align="center"><img src="docs/screenshots/3-multi-player-setup-rpn.png" alt="Multi-Player Setup now offers Internet via Retro Play Network (RPN) Server"><br><em>Multi-Player Setup now offers Internet via Retro Play Network (RPN) Server.</em></p>

<p align="center"><img src="docs/screenshots/4-host-a-game.png" alt="Host a game: pick the server, a callsign and an optional password"><br><em>Host a game: pick the server, a callsign and an optional password.</em></p>

<p align="center"><img src="docs/screenshots/5-join-a-network-game.png" alt="Join a game: open games on the server, with their seats, map and rules"><br><em>Join a game: open games on the server, with their seats, map and rules.</em></p>

## Running behind a reverse proxy
To serve it under a path such as `games.example.com/deadlock`:
1. In `rpn.env`, set `RPN_LOBBY_BIND=127.0.0.1` and `RPN_TRUST_PROXY=1`.
2. Add the `location` block from `deploy/nginx-example.conf` to your nginx site. `deploy/deadlock-mp-server.service` is
   an example systemd unit.
3. Open port 80 and the relay port (47700). The relay doesn't go through the proxy.

Players then use the Address `games.example.com/deadlock` and the Port `80`.

## Developers
- Source: the `rpn_server` package (Python standard library only). Run it with `python -m rpn_server`.
- Protocol between the game and the server: [PROTOCOL.md](PROTOCOL.md).
- `python tools/build_single_file.py` builds `dist/run_deadlock_rpn_multiplayer_server.py`; `python tools/build_exe.py`
  builds the Windows `.exe` with the server window (32-bit Python 3.8 with PyInstaller 5.x, for Windows 7 to 11).
- Releases are built by GitHub Actions (`.github/workflows/deadlock-server.yml`) when a `deadlock-server-v<version>`
  tag is pushed.
- Tests: `python -m unittest discover -s tests`.

## Legal

Unofficial and not affiliated with or endorsed by Accolade, Atari or any current rights holder. Contains no game
files; screenshots show the software running with the original game. See [LEGAL.md](../LEGAL.md) and
[THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

## Licence

GNU General Public License v3.0 ([LICENSE](../LICENSE)).
