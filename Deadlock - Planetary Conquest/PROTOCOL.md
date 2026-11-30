# Retro Play Network protocol for Deadlock: Planetary Conquest (version 1)

> Unofficial community patches, modernization tools and/or asset extractors for Accolade's Deadlock: Planetary Conquest
> (1996). Requires your own copy of the game.

The protocol between the game's side (`RETROPLAYNETWORK_DEADLOCK.DLL` in Deadlock (Unofficial) Game Tools) and a Retro
Play Network server, from Retro Game Tools. One server program provides both parts:
- **the lobby:** a small JSON-over-HTTP API that lists games and hands out tokens;
- **the relay:** a TCP service that carries each game's bytes between its host and its players, and follows retail's
  host hand-over.

Players are identified by callsign only; there are no accounts. Callsigns and game names pass an obscene-word filter.
The lobby uses plain HTTP; a reverse proxy can serve it under a path.

## Addresses
A server entry in the game has a Name, an Address and a Port.
- **Lobby base URL:** `http://<host>:<port>/<path>`. `<host>` and the optional `<path>` come from the Address, and
  `<port>` from the Port. Every lobby call below is relative to that base.
- **Relay:** the same `<host>`, on the TCP port that `GET api/v1/info` reports as `relay_port`. Paths don't apply.
- **The game's built-in entry** (Retro Play Network's public server): Address `rpn.retrogametools.com/deadlock`,
  Port `80`; base URL `http://rpn.retrogametools.com:80/deadlock`, relay `rpn.retrogametools.com:47700`.

## Lobby (HTTP, JSON)
- **Requests:** one request per connection; the server answers with `Connection: close`. Bodies are JSON, sent with
  `Content-Length`, at most 4 KB (a save upload is binary, up to 8 MB); chunked bodies are refused.
- **Answers:** JSON. An error is a 4xx or 5xx status with `{"error": "<message the player can read>"}`.

| Call | Body | Answer |
|---|---|---|
| `GET api/v1/info` | — | `{"service": "Retro Play Network", "protocol": 1, "game": "deadlock", "server_name": "...", "motd": "...", "relay_port": 47700, "heartbeat": 20}` |
| `GET api/v1/games` | — | Two lists, oldest first. `{"games": [...], "spectate": [...]}`. `games` holds games still waiting for players (not started, not full), and `spectate` holds games that allow spectators, started or not. Each entry is `{"id": 12, "name": "Ace's game", "host": "Ace", "joined": 1, "players": 4, "open_seats": 3, "age": 35, "password": false, "map_width": 64, "map_height": 48, "version": 305, "options": {...}, "spectators": true, "started": false, "save_seq": 0, "save_turn": null}`. `age` is in seconds. Details the host didn't send are `null`. |
| `POST api/v1/games` | `{"callsign": "Ace", "name": "Ace's game", "players": 4}`, plus the optional fields below | `201 {"id": 12, "host_token": "...", "relay_port": 47700, "heartbeat": 20}` |
| `POST api/v1/games/<id>/heartbeat` | `{"host_token": "...", "joined": 2, "started": false}` | `{"ok": true}`. Sets the joined count (the host's own count, the host included) and whether the game has started. |
| `POST api/v1/games/<id>/join` | `{"callsign": "Ann"}`, plus `"password"` for a password-protected game | `{"join_token": "...", "player_token": "...", "relay_port": 47700}` |
| `DELETE api/v1/games/<id>` | `{"host_token": "..."}` | `{"ok": true}` |
| `PUT api/v1/games/<id>/save` | the saved game's bytes (not JSON), with headers `X-RPN-Host-Token: <host_token>` and optionally `X-RPN-Turn: <turn>` | `{"ok": true, "seq": 3}`. Only for a game that allows spectators. |
| `GET api/v1/games/<id>/save[?since=<seq>]` | — (header `X-RPN-Password` for a password-protected game) | `200`: the latest save's bytes (`application/octet-stream`), with headers `X-RPN-Save-Seq` and `X-RPN-Turn`. `304` if nothing is newer than `since`; `204` if nothing has been uploaded yet. |

**Optional fields when hosting.** These describe the game in the Join window's list.
- `map_width`, `map_height`: 1–255.
- `version`: the game version, 0–65535 (v1.31 = 305). The Join dialog refuses a mismatch, so the list can grey such
  a game out.
- `options`: the Game Options screen (dialog 9000). Every key is optional, and an unknown key is refused (400).

  | Key | Value |
  |---|---|
  | `city_victory` | `true` / `false` (default `true`). `false` means the host switched city victory off; the DLL sets "Cities required to win" to 127, so it can't be reached. |
  | `victory_cities` | 1–111 (the victory condition's number of cities), or `null`. It is always `null` when `city_victory` is `false`. |
  | `computer_skill` | `"hog_tied"`, `"hindered"`, `"fair_fight"`, `"boosted"`, `"supercharged"` or `"custom"` |
  | `random_events`, `fast_production` | `true` / `false` |
  | `last_player_seconds` | 1–86400, or `null` when that option is off |
  | `auto_end_turn_seconds` | 1–86400, or `null` when auto end turn is off |
  | `racial_abilities` | the racial-abilities choice as shown, 1–32 characters |
  | `difficulty_rating` | 0–100000 (the "Current Difficulty Rating") |
- `password`: 1–32 printable characters; empty or absent means no password. The server keeps only a salted hash, and
  the list shows `"password": true`, never the password itself. Joining then needs `"password"`:
  - none given: 403, "This game needs a password.";
  - a wrong one: 403, "Wrong password.";
  - after 5 wrong passwords from one address within 5 minutes: 429, "Too many wrong passwords. Try again in a few
    minutes."

  The lobby is plain HTTP, so a game password travels unencrypted. That is fine for keeping strangers out of a game,
  but players shouldn't reuse a password they use anywhere else.

**Spectators:**
- **Hosting:** `"spectators": true` when hosting means "Allow Spectators". It's fixed for the game's life. The DLL shows
  such games as "(Spectators Allowed) <name>"; the label isn't part of the stored name.
- **Uploading:** after each turn, the host's DLL uploads the save (`PUT .../save`) with its current host token, so
  after a takeover the new host uploads. The server keeps only the **latest** save, in memory. Each upload gets a new
  `seq` (1, 2, 3...).
- **Fetching:** a spectator's DLL polls `GET .../save?since=<the seq it has>` and loads each new save. The full
  reveal (map, every event log, every colony) is done on the spectator's side; the server only stores and passes on
  the bytes.
- **Passwords:** a password-protected game needs `X-RPN-Password` to spectate, with the same answers and lock-out as
  joining.
- **Limits:**
  - at most 8 MB per save (413);
  - at most one upload every 2 s per game (429);
  - 512 MB for all saves together (503).

  These are settable with `RPN_MAX_SAVE_BYTES`, `RPN_SAVE_INTERVAL` and `RPN_SAVE_MEMORY`. An upload's time limit grows
  with its size (at least 64 KB/s).
- **Refusals:**
  - "Spectators aren't allowed in this game." (403) for a game without the flag;
  - 403 for a wrong or old host token;
  - 400 for an empty save or a bad `X-RPN-Turn`.

The rules the server checks:
- **Callsign:** 1–24 characters. **Game name:** 1–40 characters. Both must be printable ASCII without `|`; leading and
  trailing spaces are trimmed.
- **Word filter:** a callsign or game name containing a refused word is **rejected**, never masked. The answer is
  400, with `{"error": "The callsign contains a word that isn't allowed. Please choose another."}` (or "The game's
  name ..."). Show the message to the player as it is.
- **Players:** 2–7.
- **Heartbeats:** the host sends one at least every `heartbeat` seconds. A game unheard-of for 3 heartbeats (60 s by
  default) is dropped. A started game leaves the list but keeps sending heartbeats.
- **Joining:** `join` answers 404 if the game is gone, and 409 if it's full or has started.
- **Tokens:**
  - a `join_token` is good for one relay connection, within 60 s;
  - a `host_token` and a `player_token` last 24 hours;
  - a takeover replaces the host token, and the old one then gets 403.
- **Limits:** each address may host 3 games at once (429); the server holds 1,000 games in all (503).

## Relay (TCP)
Every connection starts with one ASCII line ending in `\n`, at most 256 bytes, sent within 10 seconds. The relay
answers `OK\n` (`OK <host_token>\n` for `TAKEOVER`), or `ERR <reason>\n` and closes. Slave numbers are retail's,
0–6, where slave k is player k+1.

| Line | From | Meaning |
|---|---|---|
| `HOST <host_token>` | the game's first host | Opens the host's **control line**, which stays open for the game. |
| `INCOMING <link> <slave>` | relay → host, on the control line | A player wants a link. `<slave>` is `-` for a first join (the host gives the number), or the player's slave number when they are re-linking after a hand-over. |
| `BIND <link> <slave>` | the host, on a **new** connection | Accepts that player as `<slave>` (0–6); for a re-link it must be the slave from `INCOMING`. After `OK`, this connection is that player's traffic, both ways. |
| `JOIN <join_token>` | a joining player | Asks the host for a link. After `OK`, raw bytes to and from the host's link. |
| `TAKEOVER <player_token>` | the new master (`NetNewMasterSetup`) | Becomes the game's host: a new control line. The answer `OK <host_token>` carries the new host's lobby token, and the heartbeat duty and host callsign move to this player. |
| `SWITCH <player_token> <slave>` | every other slave (`NetSwitchMasters(N)`, `<slave>` = N−1) | Re-links to the host whose slave number is `<slave>`. The relay sends that host `INCOMING <link> <my slave>`, and answers `OK` once it binds. |

The flow:
1. **Starting a game:** the host creates it in the lobby and opens its control line with `HOST`.
2. **A player joins:** they ask the lobby (`join`), then connect with `JOIN`. The relay sends the host
   `INCOMING <link> -`. The host opens a new connection with `BIND <link> <slave>`, giving the lowest free slave
   number, and both sides get `OK`. From then on the relay passes the game's bytes unread. To the game this is the LAN
   model: the master holds one connection per slave.
3. **Hand-over** (orderly, or after a host crash; the game, through the DLLs, picks the new master):
   - The new master sends `TAKEOVER <player_token>`. The **old host's control line and links stay open** until they
     close by themselves: the old master still has to receive 0x33 through them.
   - Every other slave sends `SWITCH <player_token> <N-1>`. A `SWITCH` may arrive before the `TAKEOVER`; the relay
     waits up to 15 s for that host to appear. The new host gets `INCOMING <link> <slave>` and answers
     `BIND <link> <slave>`.
   - If no such host appears, or it doesn't bind in time, the answer is `ERR host did not answer`, and
     `NetSwitchMasters` returns 0, as retail does.
   - A game can be handed over more than once. The relay never picks a new host itself.
4. **When a host's control line closes:** the game waits **30 s** for a `TAKEOVER`. If none comes, the relay closes
   whatever links are left and forgets the game. Links close by themselves when either end closes; when one end
   closes, the relay closes the other.

`ERR` reasons:

| Reason | When |
|---|---|
| `bad request` | malformed first line or wrong number of words |
| `unknown command` | the first word isn't one of the commands above |
| `bad host token` | an invalid host token, a closed game, or a host token replaced by a takeover |
| `bad join token` | an invalid or expired join token |
| `join token already used` | the join token has already been used |
| `not a player of this game` | the token is invalid, or that player was never linked into this game |
| `already the host` | this player is already the host |
| `game closed` | the lobby no longer has the game |
| `game already has a host connected` | a second host line for the same game |
| `host not connected` | the game has no host right now |
| `host did not answer` | the host didn't bind within 15 s, or isn't reading its control line |
| `game is full` | the game already has 16 links, bound or waiting |
| `unknown link` / `link expired` | a `BIND` for a link the relay doesn't know, or one whose player gave up |
| `wrong slave number` | a `BIND` slave that is out of range, or not the one in `INCOMING` |
| `slave number already linked` | the host already has a link for that slave |
| `too many connections` | 32 connections from one address |
| `server busy` | 2,000 connections in all |

Bound links have **no idle timeout**. The DLLs send their own keep-alive frames inside the link (every 1 s; a link
is lost after 15 s of silence, which the player can adjust), and decide for themselves when a link is dead. The relay never reads the game's bytes.
