# SED-game

## SED (Shuffle. Exchange. Dominate) — The Traditional Friends Game

**Three Matches. One Tap. First Place!**

SED is a mobile-friendly, live party card game. Each player chooses their own category and one favourite, which becomes three matching cards. The server shuffles and deals the cards. Players pass one card on their turn. To call SED, a player's entire hand must contain exactly three cards, all with the same category and favourite value. Pass any extra cards before calling SED.

## Features

- Create or join live rooms using short room codes; 3–8 players per game.
- Hosts can copy a shareable invite URL; opening it launches the join form with the room code prefilled.
- Host-controlled clockwise or anticlockwise passing, ready status, and live lobby/game updates over WebSockets.
- Independent player categories from Hero, Fruit, Colour, Animal, Food, Sports, or Custom.
- One category-and-favourite selection per player, automatically represented by three cards; duplicate combinations and usernames are rejected case-insensitively.
- Host-controlled player removal, including WebSocket disconnect and session revocation.
- Players can leave explicitly; their seat and category/favourite selection are released, and the next remaining player becomes host if the host leaves.
- Server-generated card IDs, cryptographic shuffle, even dealing, private per-player hands, and server-validated turns and SED calls.
- SQLite persistence, random player session credentials, reconnection snapshots, and same-device pass-and-play with a private-hand screen.
- Animated results/leaderboard, restart, responsive layouts, and optional synthesized sound effects.

## Project layout

```text
sed/
├── backend/
│   ├── app/main.py             # FastAPI, persistence boundary, game rules and WebSocket
│   ├── tests/test_game.py      # API, rules, persistence and WebSocket tests
│   ├── requirements.txt
│   └── requirements-dev.txt
├── frontend/
│   ├── src/App.tsx             # Home, lobby, selection, game and results
│   ├── src/api.ts              # Typed REST/WebSocket client
│   ├── src/index.css
│   └── vite.config.ts
└── .env.example
```

## Run locally on Windows

Use two PowerShell terminals from `E:\sed`.

### Backend (Python 3.11+)

```powershell
cd E:\sed\backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
Copy-Item ..\.env.example ..\.env
python -m uvicorn app.main:app --reload --env-file ..\.env --host 127.0.0.1 --port 8000
```

The health check is <http://127.0.0.1:8000/api/health>; interactive API docs are at <http://127.0.0.1:8000/docs>.

### Frontend

```powershell
cd E:\sed\frontend
npm install
npm run dev
```

Open the Vite URL (usually <http://localhost:5173>). Vite proxies both API requests and WebSocket connections to the backend.

### Tests and production build

```powershell
cd E:\sed\backend
.\.venv\Scripts\Activate.ps1
python -m pytest -q

cd E:\sed\frontend
npm run build
```

<img width="1536" height="1024" alt="be2c5c54-fba9-4152-9670-2efa787d44b1" src="https://github.com/user-attachments/assets/a57b6bb1-2431-4c77-a4bc-77c6a34a78d4" />


## Configuration

Copy [.env.example](./.env.example) to `.env` and adjust:

| Variable | Default | Purpose |
| --- | --- | --- |
| `SED_DATABASE_PATH` | `data/sed.sqlite3` in `.env.example` | SQLite file location. Relative paths resolve from the backend process working directory. |
| `SED_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed browser origins. |
| `VITE_API_BASE_URL` | Empty (same-origin requests) | Frontend build-time API origin. Set to the deployed backend origin when the frontend and backend use separate hosts; REST and WebSocket traffic use this origin. |

The database file is created automatically. `.env`, the SQLite file, and Python/Node build artifacts are ignored by Git.

## Game/API flow

1. Create a multiplayer room or a same-device room; joiners receive separate random session tokens and case-insensitive unique room usernames.
2. Each player selects their own category and one favourite, then readies up. The backend rejects duplicate category-and-favourite combinations after trimming whitespace and case-folding the favourite.
3. The host starts once at least three players are ready. The backend generates three unique cards for each player's selected combination, securely shuffles and deals the complete deck as evenly as possible.
4. On each turn, the active player passes exactly one card to the next active player in the selected direction. A player may call SED only when their entire hand contains exactly three cards with the same category and favourite value; extra cards must be passed away first.
5. A valid call removes exactly three matching cards and awards a position. Once one player remains, they take the last place and the game ends.
6. `/api/rooms/{code}/ws?token=...` sends public room state plus only the authenticated connection's own hand. A reconnect sends a fresh snapshot; the UI also refreshes the session over REST.

Important routes are `POST /api/rooms`, `POST /api/rooms/{code}/join`, `GET /api/rooms/{code}`, `POST /category`, `/favorites`, `/ready`, `/direction`, `/start`, `/pass`, `/sed`, `/players/{player_id}/remove`, `/leave`, and `/reset`. Mutating requests use `Authorization: Bearer <player-token>`. Each player controls only their own category and favourite; changing a category or favourite is restricted to the lobby. Passing direction, game start, and player removal remain host-controlled. Removing or leaving revokes that player's session and selection, discards remaining cards during an active game, closes their live sockets, and broadcasts the updated room. When a multiplayer host leaves, the next remaining player in room order becomes host. Leaving a same-device room as its host ends the room for everyone.

<img width="1087" height="646" alt="Screenshot 2026-12-24 095253" src="https://github.com/user-attachments/assets/50655f86-e1fe-4604-9e80-14226ba0b88d" />

<img width="390" height="428" alt="Screenshot 2026-12-24 095331" src="https://github.com/user-attachments/assets/dc678ca8-2903-49a9-bcb5-c0340dc109c5" />

<img width="1085" height="785" alt="Screenshot 2026-12-24 095409" src="https://github.com/user-attachments/assets/6bd8812f-387d-4e9b-a961-165a8783b494" />

<img width="463" height="395" alt="Screenshot 2026-12-24 095425" src="https://github.com/user-attachments/assets/f6749d98-da29-49d5-8291-681549114825" />

<img width="1917" height="875" alt="Screenshot 2026-12-24 100215" src="https://github.com/user-attachments/assets/1958477b-9668-414e-854b-f91b8a4d53b0" />

<img width="1093" height="293" alt="Screenshot 2026-12-24 100329" src="https://github.com/user-attachments/assets/fd230a9b-6736-46bd-a448-7069bbd74326" />

<img width="1217" height="820" alt="Screenshot 2026-12-24 100404" src="https://github.com/user-attachments/assets/9eb325eb-cd7a-4d3d-885b-c88e5487a339" />



## Deployment preparation

- Build with `npm run build`; serve `frontend/dist` from a static host.
- Run FastAPI behind HTTPS/WSS and set `SED_CORS_ORIGINS` to the exact deployed frontend origin. For a separate frontend host, configure `VITE_API_BASE_URL` in the frontend host's build environment to the backend origin (for example, `https://sed-api.example.com`); the browser connects directly to the backend for REST and WebSockets.
- Mount persistent storage for SQLite and back it up. For a multi-instance production deployment, replace the current SQLite `RoomStore` and in-process WebSocket registry with a PostgreSQL-backed repository and shared pub/sub (for example, Redis); the current implementation is intended for local/single-process use.
- Use HTTPS/WSS in production, set strict reverse-proxy limits and rate limits for room/session endpoints, and rotate/revoke session credentials if an account system is added.

## Current limitations

- PostgreSQL is a documented production migration target, not an included or tested database adapter. The current room store and live WebSocket registry are local, single-process SQLite/in-memory implementations; horizontal scaling requires shared storage and pub/sub.
- There is no account system, internet matchmaking, deployment manifest, or hosted database configuration. Anyone with a room code can join while its lobby is open; a player token is required for subsequent actions.
- Same-device play is intentionally pass-and-play on one browser, so player privacy relies on handing the device to the correct person.
