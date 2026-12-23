from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

MIN_PLAYERS = 3
MAX_PLAYERS = 8
ROOM_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CARD_EMOJI = {
    "Hero": "🦸",
    "Fruit": "🍓",
    "Colour": "🎨",
    "Animal": "🐯",
    "Food": "🍕",
    "Sports": "⚽",
    "Custom": "✨",
}
VALID_CATEGORIES = frozenset(CARD_EMOJI)
Category = Literal["Hero", "Fruit", "Colour", "Animal", "Food", "Sports", "Custom"]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def database_path() -> Path:
    configured = os.getenv("SED_DATABASE_PATH")
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[1] / "data" / "sed.sqlite3"


class RoomStore:
    """Persistence boundary; the room document is independent of game rules."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS rooms "
                "(code TEXT PRIMARY KEY, state_json TEXT NOT NULL, updated_at TEXT NOT NULL)"
            )

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def all(self) -> list[dict]:
        with self.connect() as db:
            stored = [json.loads(row["state_json"]) for row in db.execute("SELECT state_json FROM rooms")]
        return [normalize_room(room) for room in stored]

    def save(self, room: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO rooms(code, state_json, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(code) DO UPDATE SET state_json=excluded.state_json, "
                "updated_at=excluded.updated_at",
                (room["code"], json.dumps(room, separators=(",", ":")), utc_now()),
            )

    def delete(self, code: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM rooms WHERE code = ?", (code,))


def normalize_room(room: dict) -> dict:
    """Upgrade persisted room documents while keeping already-dealt hands intact."""
    host = next((player for player in room["players"] if player["id"] == room["host_id"]), None)
    old_favorites = host.get("favorites", []) if host else []
    legacy_category = old_favorites[0].get("category") if old_favorites else None
    category = room.get("category")
    room["category"] = category if category in VALID_CATEGORIES else (
        legacy_category if legacy_category in VALID_CATEGORIES else "Animal"
    )
    room.setdefault("round_passers", [])
    for player in room["players"]:
        if "favorite" not in player:
            legacy_favorites = player.pop("favorites", [])
            player["favorite"] = (
                str(legacy_favorites[0].get("value", "")).strip()
                if legacy_favorites
                else None
            )
        else:
            legacy_favorites = player.pop("favorites", [])
        if player.get("category") not in VALID_CATEGORIES:
            legacy_category = legacy_favorites[0].get("category") if legacy_favorites else None
            if legacy_category in VALID_CATEGORIES:
                player["category"] = legacy_category
            else:
                player["category"] = room["category"] if player.get("favorite") else None
    return room


store = RoomStore(database_path())
rooms: dict[str, dict] = {room["code"]: room for room in store.all()}
connections: dict[str, list[tuple[WebSocket, str]]] = {}
state_lock = threading.RLock()

app = FastAPI(title="SED API", version="1.0.0")
origins = [
    origin.strip()
    for origin in os.getenv(
        "SED_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
    ).split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def prevent_room_state_caching(request: Request, call_next):
    response = await call_next(request)
    if request.url.path == "/api/rooms" or request.url.path.startswith("/api/rooms/"):
        response.headers["Cache-Control"] = "no-store"
    return response


class CreateRoomRequest(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    avatar: str = Field(default="🧑", max_length=12)
    mode: Literal["multiplayer", "local"] = "multiplayer"


class JoinRoomRequest(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    avatar: str = Field(default="🧑", max_length=12)


class ReadyRequest(BaseModel):
    ready: bool


class FavoriteRequest(BaseModel):
    favorite: str = Field(min_length=1, max_length=32)
    category: Category | None = None


class CategoryRequest(BaseModel):
    category: Category


class PassRequest(BaseModel):
    card_id: str = Field(min_length=1, max_length=64)


class DirectionRequest(BaseModel):
    direction: Literal["clockwise", "anticlockwise"]


def normalize_username(value: str) -> str:
    return " ".join(value.split())


def username_key(value: str) -> str:
    return normalize_username(value).casefold()


def favorite_key(value: str) -> str:
    return value.strip().casefold()


def selection_exists(room: dict, player_id: str, category: str, favorite: str) -> bool:
    return any(
        other["id"] != player_id
        and other.get("category") == category
        and other.get("favorite")
        and favorite_key(other["favorite"]) == favorite_key(favorite)
        for other in room["players"]
    )


def normalized_code(code: str) -> str:
    return code.strip().upper()


def find_room(code: str) -> dict:
    room = rooms.get(normalized_code(code))
    if room is None:
        raise HTTPException(status_code=404, detail="Room not found.")
    return room


def authorize(room: dict, authorization: str | None) -> dict:
    token = authorization.removeprefix("Bearer ").strip() if authorization else ""
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    for player in room["players"]:
        if secrets.compare_digest(player["token_hash"], token_hash):
            return player
    raise HTTPException(status_code=401, detail="A valid player session is required.")


def public_state(room: dict, player_id: str | None = None) -> dict:
    player = next((p for p in room["players"] if p["id"] == player_id), None)
    private_hand = []
    public_players = []
    if player:
        private_hand = [
            {
                "id": card_id,
                "category": room["cards"][card_id]["category"],
                "value": room["cards"][card_id]["value"],
                "emoji": room["cards"][card_id]["emoji"],
            }
            for card_id in player["hand"]
            if card_id in room["cards"]
        ]
    for member in room["players"]:
        public_player = {
            "id": member["id"],
            "name": member["name"],
            "avatar": member["avatar"],
            "ready": member["ready"],
            "has_favorites": bool(member.get("favorite") and member.get("category")),
            "active": member["active"],
            "hand_count": len(member["hand"]),
        }
        if room["status"] == "lobby":
            public_player.update(
                {"category": member.get("category"), "favorite": member.get("favorite")}
            )
        public_players.append(public_player)
    return {
        "code": room["code"],
        "mode": room["mode"],
        "status": room["status"],
        "category": room["category"],
        "host_id": room["host_id"],
        "direction": room["direction"],
        "players": public_players,
        "current_turn": room["current_turn"],
        "round": room["round"],
        "rankings": room["rankings"],
        "last_event": room["last_event"],
        "hand": private_hand,
    }


def set_event(room: dict, kind: str, message: str, **extra: object) -> None:
    room["last_event"] = {"type": kind, "message": message, "at": utc_now(), **extra}


def persist(room: dict) -> None:
    store.save(room)


def active_players(room: dict) -> list[dict]:
    return [player for player in room["players"] if player["active"]]


def award_last_player(room: dict) -> None:
    remaining = active_players(room)
    if len(remaining) == 1:
        last = remaining[0]
        last["active"] = False
        room["rankings"].append({"player_id": last["id"], "name": last["name"], "position": len(room["rankings"]) + 1})
        set_event(room, "finish", f"{last['name']} takes the final place!", player_id=last["id"])
        room["status"] = "finished"
        room["current_turn"] = None


def remove_room_player(room: dict, target: dict, event_type: str) -> None:
    old_order = [member["id"] for member in room["players"]]
    target_index = old_order.index(target["id"])
    was_current_turn = room["current_turn"] == target["id"]
    for card_id in target["hand"]:
        room["cards"].pop(card_id, None)
    room["players"].remove(target)
    room["round_passers"] = [
        passed_id for passed_id in room["round_passers"] if passed_id != target["id"]
    ]

    if room["status"] == "game" and target["active"]:
        if was_current_turn:
            active_ids = {member["id"] for member in active_players(room)}
            eligible = active_ids.difference(room["round_passers"])
            if not eligible and active_ids:
                room["round_passers"] = []
                room["round"] += 1
                eligible = active_ids
            step = 1 if room["direction"] == "clockwise" else -1
            room["current_turn"] = next(
                (
                    old_order[(target_index + step * offset) % len(old_order)]
                    for offset in range(1, len(old_order) + 1)
                    if old_order[(target_index + step * offset) % len(old_order)] in eligible
                ),
                None,
            )
        if len(active_players(room)) == 1:
            award_last_player(room)
        elif not active_players(room):
            room["status"] = "finished"
            room["current_turn"] = None

    message = (
        f"{target['name']} left the room."
        if event_type == "leave"
        else f"{target['name']} was removed from the room."
    )
    set_event(room, event_type, message, player_id=target["id"])


def detach_player_sockets(code: str, player_id: str) -> list[WebSocket]:
    removed = [
        socket
        for socket, connected_player_id in connections.get(code, [])
        if connected_player_id == player_id
    ]
    connections[code] = [
        entry for entry in connections.get(code, []) if entry[1] != player_id
    ]
    return removed


async def close_player_sockets(sockets: list[WebSocket], close_code: int, reason: str) -> None:
    for socket in sockets:
        try:
            await socket.close(code=close_code, reason=reason)
        except (RuntimeError, WebSocketDisconnect, OSError):
            pass


def next_active_player(room: dict, player_id: str) -> dict:
    active = active_players(room)
    ids = [player["id"] for player in active]
    if len(ids) < 2:
        raise HTTPException(status_code=409, detail="There is no player to pass a card to.")
    index = ids.index(player_id)
    step = 1 if room["direction"] == "clockwise" else -1
    return active[(index + step) % len(active)]


def next_unpassed_turn(room: dict, player_id: str) -> str:
    player_order = [player["id"] for player in room["players"]]
    active_ids = {player["id"] for player in active_players(room)}
    eligible = active_ids.difference(room["round_passers"])
    if not eligible:
        room["round_passers"] = []
        room["round"] += 1
        eligible = active_ids
    index = player_order.index(player_id)
    step = 1 if room["direction"] == "clockwise" else -1
    for offset in range(1, len(player_order) + 1):
        candidate = player_order[(index + step * offset) % len(player_order)]
        if candidate in eligible:
            return candidate
    raise HTTPException(status_code=409, detail="No active player is available for the next turn.")


def state_for_authorization(room: dict, authorization: str | None) -> tuple[dict, dict]:
    player = authorize(room, authorization)
    return player, public_state(room, player["id"])


def generate_room_code() -> str:
    for _ in range(20):
        code = "".join(secrets.choice(ROOM_ALPHABET) for _ in range(5))
        if code not in rooms:
            return code
    raise HTTPException(status_code=503, detail="Could not allocate a room code. Try again.")


async def broadcast(room: dict) -> None:
    code = room["code"]
    open_connections = connections.get(code, [])
    disconnected: list[tuple[WebSocket, str]] = []
    for socket, player_id in list(open_connections):
        try:
            await socket.send_json({"type": "state", "state": public_state(room, player_id)})
        except (RuntimeError, WebSocketDisconnect):
            disconnected.append((socket, player_id))
    if disconnected:
        connections[code] = [entry for entry in open_connections if entry not in disconnected]


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "sed-api"}


@app.post("/api/rooms", status_code=201)
async def create_room(request: CreateRoomRequest) -> dict:
    name = normalize_username(request.name)
    if not name:
        raise HTTPException(status_code=422, detail="Player name cannot be blank.")
    with state_lock:
        code = generate_room_code()
        token = secrets.token_urlsafe(32)
        player = {
            "id": secrets.token_urlsafe(10),
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "name": name,
            "avatar": request.avatar,
            "ready": False,
            "active": True,
            "favorite": None,
            "category": None,
            "hand": [],
        }
        room = {
            "code": code,
            "mode": request.mode,
            "status": "lobby",
            "category": "Animal",
            "host_id": player["id"],
            "direction": "clockwise",
            "players": [player],
            "cards": {},
            "current_turn": None,
            "round": 0,
            "round_passers": [],
            "rankings": [],
            "last_event": None,
            "created_at": utc_now(),
        }
        rooms[code] = room
        persist(room)
        return {"player_id": player["id"], "token": token, "room": public_state(room, player["id"])}


@app.post("/api/rooms/{code}/join", status_code=201)
async def join_room(code: str, request: JoinRoomRequest) -> dict:
    name = normalize_username(request.name)
    if not name:
        raise HTTPException(status_code=422, detail="Player name cannot be blank.")
    with state_lock:
        room = find_room(code)
        if room["status"] != "lobby":
            raise HTTPException(status_code=409, detail="This game has already started.")
        if len(room["players"]) >= MAX_PLAYERS:
            raise HTTPException(status_code=409, detail=f"Rooms can have at most {MAX_PLAYERS} players.")
        if any(username_key(player["name"]) == username_key(name) for player in room["players"]):
            raise HTTPException(
                status_code=409,
                detail="Username already taken. Please choose another username.",
            )
        token = secrets.token_urlsafe(32)
        player = {
            "id": secrets.token_urlsafe(10),
            "token_hash": hashlib.sha256(token.encode()).hexdigest(),
            "name": name,
            "avatar": request.avatar,
            "ready": False,
            "active": True,
            "favorite": None,
            "category": None,
            "hand": [],
        }
        room["players"].append(player)
        set_event(room, "join", f"{name} joined the table.", player_id=player["id"])
        persist(room)
    await broadcast(room)
    return {"player_id": player["id"], "token": token, "room": public_state(room, player["id"])}


@app.get("/api/rooms/{code}")
async def get_room(code: str, authorization: str | None = Header(default=None)) -> dict:
    room = find_room(code)
    player, state = state_for_authorization(room, authorization)
    return {"player_id": player["id"], "room": state}


@app.post("/api/rooms/{code}/favorites")
async def set_favorites(
    code: str, request: FavoriteRequest, authorization: str | None = Header(default=None)
) -> dict:
    favorite = request.favorite.strip()
    if not favorite:
        raise HTTPException(status_code=422, detail="Favourite cannot be blank.")
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        if room["status"] != "lobby":
            raise HTTPException(status_code=409, detail="Favourites can only be changed in the lobby.")
        category = request.category or player.get("category")
        if category is None:
            raise HTTPException(status_code=409, detail="Choose your category before choosing a favourite.")
        if selection_exists(room, player["id"], category, favorite):
            raise HTTPException(
                status_code=409,
                detail="This category and favourite combination is already selected. Please choose another!",
            )
        player["category"] = category
        player["favorite"] = favorite
        player["ready"] = False
        set_event(
            room,
            "selection",
            f"{player['name']} chose {category} · {favorite}.",
            player_id=player["id"],
        )
        persist(room)
    await broadcast(room)
    return {"room": public_state(room, player["id"])}


@app.post("/api/rooms/{code}/category")
async def set_category(
    code: str, request: CategoryRequest, authorization: str | None = Header(default=None)
) -> dict:
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        if room["status"] != "lobby":
            raise HTTPException(status_code=409, detail="The category is locked after the game starts.")
        favorite = player.get("favorite")
        if favorite and selection_exists(room, player["id"], request.category, favorite):
            raise HTTPException(
                status_code=409,
                detail="This category and favourite combination is already selected. Please choose another!",
            )
        if player.get("category") != request.category:
            player["category"] = request.category
            player["ready"] = False
        set_event(
            room,
            "selection",
            f"{player['name']} chose the {request.category} category.",
            player_id=player["id"],
        )
        persist(room)
    await broadcast(room)
    return {"room": public_state(room, player["id"])}


@app.post("/api/rooms/{code}/ready")
async def set_ready(
    code: str, request: ReadyRequest, authorization: str | None = Header(default=None)
) -> dict:
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        if room["status"] != "lobby":
            raise HTTPException(status_code=409, detail="The lobby is closed.")
        if request.ready and (not player.get("favorite") or not player.get("category")):
            raise HTTPException(status_code=409, detail="Choose a category and favourite before readying up.")
        player["ready"] = request.ready
        set_event(room, "ready", f"{player['name']} is {'ready' if request.ready else 'not ready'}.", player_id=player["id"])
        persist(room)
    await broadcast(room)
    return {"room": public_state(room, player["id"])}


@app.post("/api/rooms/{code}/direction")
async def set_direction(
    code: str, request: DirectionRequest, authorization: str | None = Header(default=None)
) -> dict:
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        if player["id"] != room["host_id"]:
            raise HTTPException(status_code=403, detail="Only the host can change the passing direction.")
        if room["status"] != "lobby":
            raise HTTPException(status_code=409, detail="Passing direction is locked after the game starts.")
        room["direction"] = request.direction
        persist(room)
    await broadcast(room)
    return {"room": public_state(room, player["id"])}


@app.post("/api/rooms/{code}/start")
async def start_game(code: str, authorization: str | None = Header(default=None)) -> dict:
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        if player["id"] != room["host_id"]:
            raise HTTPException(status_code=403, detail="Only the host can start the game.")
        if room["status"] != "lobby":
            raise HTTPException(status_code=409, detail="This game is not in the lobby.")
        if not MIN_PLAYERS <= len(room["players"]) <= MAX_PLAYERS:
            raise HTTPException(status_code=409, detail=f"SED needs {MIN_PLAYERS}–{MAX_PLAYERS} players.")
        if any(not p["ready"] or not p.get("favorite") or not p.get("category") for p in room["players"]):
            raise HTTPException(status_code=409, detail="Everyone must choose a category and favourite and be ready.")
        cards: dict[str, dict] = {}
        for p in room["players"]:
            for _ in range(3):
                favorite = p["favorite"]
                card_id = secrets.token_urlsafe(12)
                cards[card_id] = {
                    "id": card_id,
                    "category": p["category"],
                    "value": favorite,
                    "emoji": CARD_EMOJI[p["category"]],
                    "original_owner": p["id"],
                    "owner": None,
                }
        deck = list(cards)
        secrets.SystemRandom().shuffle(deck)
        for p in room["players"]:
            p["hand"] = []
            p["active"] = True
        for index, card_id in enumerate(deck):
            owner = room["players"][index % len(room["players"])]
            owner["hand"].append(card_id)
            cards[card_id]["owner"] = owner["id"]
        room["cards"] = cards
        room["status"] = "game"
        room["round"] = 1
        room["round_passers"] = []
        room["current_turn"] = room["players"][0]["id"]
        room["rankings"] = []
        set_event(room, "start", "The cards are dealt. Let the passing begin!")
        persist(room)
    await broadcast(room)
    return {"room": public_state(room, player["id"])}


@app.post("/api/rooms/{code}/pass")
async def pass_card(
    code: str, request: PassRequest, authorization: str | None = Header(default=None)
) -> dict:
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        if room["status"] != "game":
            raise HTTPException(status_code=409, detail="There is no active game.")
        if not player["active"]:
            raise HTTPException(status_code=403, detail="Finished players cannot pass cards.")
        if room["current_turn"] != player["id"]:
            raise HTTPException(status_code=409, detail="Wait for your turn before passing.")
        if player["id"] in room["round_passers"]:
            raise HTTPException(status_code=409, detail="You have already passed this round.")
        if request.card_id not in player["hand"]:
            raise HTTPException(status_code=403, detail="That card is not in your hand.")
        recipient = next_active_player(room, player["id"])
        player["hand"].remove(request.card_id)
        recipient["hand"].append(request.card_id)
        room["cards"][request.card_id]["owner"] = recipient["id"]
        room["round_passers"].append(player["id"])
        active_ids = [p["id"] for p in active_players(room)]
        remaining_turns = [pid for pid in active_ids if pid not in room["round_passers"]]
        if remaining_turns:
            current_index = active_ids.index(player["id"])
            step = 1 if room["direction"] == "clockwise" else -1
            for offset in range(1, len(active_ids) + 1):
                candidate = active_ids[(current_index + step * offset) % len(active_ids)]
                if candidate in remaining_turns:
                    room["current_turn"] = candidate
                    break
        else:
            room["round_passers"] = []
            room["round"] += 1
            room["current_turn"] = next_active_player(room, player["id"])["id"]
        set_event(room, "pass", f"{player['name']} passed one card to {recipient['name']}.", player_id=player["id"])
        persist(room)
    await broadcast(room)
    return {"room": public_state(room, player["id"])}


@app.post("/api/rooms/{code}/sed")
async def call_sed(code: str, authorization: str | None = Header(default=None)) -> dict:
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        if room["status"] != "game":
            raise HTTPException(status_code=409, detail="There is no active game.")
        if not player["active"]:
            raise HTTPException(status_code=403, detail="You have already finished.")
        if len(player["hand"]) > 3:
            raise HTTPException(
                status_code=409,
                detail="Pass your extra card before calling SED.",
            )
        if len(player["hand"]) < 3:
            raise HTTPException(
                status_code=409,
                detail="You need exactly three cards to call SED.",
            )
        counts = Counter(
            (room["cards"][card_id]["category"], room["cards"][card_id]["value"].casefold())
            for card_id in player["hand"]
            if card_id in room["cards"]
        )
        matching = next((key for key, count in counts.items() if count == 3), None)
        if matching is None:
            raise HTTPException(
                status_code=409,
                detail="All three cards must have the same category and favourite to call SED.",
            )
        matched_ids: list[str] = []
        for card_id in player["hand"]:
            card = room["cards"].get(card_id)
            if card and (card["category"], card["value"].casefold()) == matching:
                matched_ids.append(card_id)
                if len(matched_ids) == 3:
                    break
        for card_id in matched_ids:
            player["hand"].remove(card_id)
            del room["cards"][card_id]
        player["active"] = False
        position = len(room["rankings"]) + 1
        room["rankings"].append({"player_id": player["id"], "name": player["name"], "position": position})
        room["round_passers"] = [pid for pid in room["round_passers"] if pid != player["id"]]
        if room["current_turn"] == player["id"]:
            room["current_turn"] = next_unpassed_turn(room, player["id"])
        if len(active_players(room)) <= 1:
            award_last_player(room)
        if not active_players(room):
            room["status"] = "finished"
            room["current_turn"] = None
        set_event(room, "sed", f"{player['name']} called SED and took place {position}!", player_id=player["id"], position=position)
        persist(room)
    await broadcast(room)
    return {"room": public_state(room, player["id"])}


@app.post("/api/rooms/{code}/players/{player_id}/remove")
async def remove_player(
    code: str, player_id: str, authorization: str | None = Header(default=None)
) -> dict:
    with state_lock:
        room = find_room(code)
        host = authorize(room, authorization)
        if host["id"] != room["host_id"]:
            raise HTTPException(status_code=403, detail="Only the host can remove players.")
        if room["status"] == "finished":
            raise HTTPException(status_code=409, detail="The finished game cannot be changed.")
        target = next((member for member in room["players"] if member["id"] == player_id), None)
        if target is None:
            raise HTTPException(status_code=404, detail="Player not found in this room.")
        if target["id"] == host["id"]:
            raise HTTPException(status_code=409, detail="The host cannot remove themselves.")
        if room["status"] == "game" and not target["active"]:
            raise HTTPException(status_code=409, detail="A player who has finished cannot be removed.")

        old_order = [member["id"] for member in room["players"]]
        target_index = old_order.index(target["id"])
        was_current_turn = room["current_turn"] == target["id"]
        for card_id in target["hand"]:
            room["cards"].pop(card_id, None)
        room["players"].remove(target)
        room["round_passers"] = [
            passed_id for passed_id in room["round_passers"] if passed_id != target["id"]
        ]

        if room["status"] == "game":
            if was_current_turn:
                active_ids = {member["id"] for member in active_players(room)}
                eligible = active_ids.difference(room["round_passers"])
                if not eligible:
                    room["round_passers"] = []
                    room["round"] += 1
                    eligible = active_ids
                step = 1 if room["direction"] == "clockwise" else -1
                room["current_turn"] = next(
                    (
                        old_order[(target_index + step * offset) % len(old_order)]
                        for offset in range(1, len(old_order) + 1)
                        if old_order[(target_index + step * offset) % len(old_order)] in eligible
                    ),
                    None,
                )
            if len(active_players(room)) == 1:
                award_last_player(room)
            elif not active_players(room):
                room["status"] = "finished"
                room["current_turn"] = None

        removed_connections = [
            socket
            for socket, connected_player_id in connections.get(room["code"], [])
            if connected_player_id == target["id"]
        ]
        connections[room["code"]] = [
            entry
            for entry in connections.get(room["code"], [])
            if entry[1] != target["id"]
        ]
        set_event(room, "remove", f"{target['name']} was removed from the room.", player_id=target["id"])
        persist(room)

    for socket in removed_connections:
        try:
            await socket.close(code=4403, reason="Removed from room by host")
        except (RuntimeError, WebSocketDisconnect, OSError):
            pass
    await broadcast(room)
    return {"room": public_state(room, host["id"])}


@app.post("/api/rooms/{code}/leave")
async def leave_room(code: str, authorization: str | None = Header(default=None)) -> dict:
    should_broadcast = False
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        player_id = player["id"]
        if room["mode"] == "local":
            if player_id != room["host_id"]:
                raise HTTPException(
                    status_code=403,
                    detail="The host must end a same-device game for everyone.",
                )
            removed_connections = [
                socket for socket, _ in connections.pop(code, [])
            ]
            rooms.pop(code, None)
            store.delete(code)
            next_host_id = None
        else:
            player_name = player["name"]
            was_host = player_id == room["host_id"]
            remove_room_player(room, player, "leave")
            removed_connections = detach_player_sockets(code, player_id)
            if not room["players"]:
                rooms.pop(code, None)
                store.delete(code)
                removed_connections.extend(socket for socket, _ in connections.pop(code, []))
                next_host_id = None
            else:
                next_host_id = room["host_id"]
            if was_host and room["players"]:
                room["host_id"] = room["players"][0]["id"]
                next_host_name = room["players"][0]["name"]
                room["last_event"]["message"] = (
                    f"{player_name} left the room. {next_host_name} is now the host."
                )
                next_host_id = room["host_id"]
            if room["players"]:
                persist(room)
                should_broadcast = True

    await close_player_sockets(removed_connections, 4402, "Player left the room")
    if should_broadcast:
        await broadcast(room)
    return {"left": True, "host_id": next_host_id}


@app.post("/api/rooms/{code}/reset")
async def reset_game(code: str, authorization: str | None = Header(default=None)) -> dict:
    with state_lock:
        room = find_room(code)
        player = authorize(room, authorization)
        if player["id"] != room["host_id"]:
            raise HTTPException(status_code=403, detail="Only the host can restart this game.")
        for member in room["players"]:
            member.update({"ready": False, "active": True, "favorite": None, "category": None, "hand": []})
        room.update(
            {
                "status": "lobby",
                "cards": {},
                "current_turn": None,
                "round": 0,
                "round_passers": [],
                "rankings": [],
                "last_event": None,
            }
        )
        persist(room)
    await broadcast(room)
    return {"room": public_state(room, player["id"])}


@app.websocket("/api/rooms/{code}/ws")
async def room_websocket(websocket: WebSocket, code: str, token: str) -> None:
    room = rooms.get(normalized_code(code))
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    player = next((p for p in room["players"] if secrets.compare_digest(p["token_hash"], token_hash)), None) if room else None
    if not room or not player:
        await websocket.close(code=4401, reason="Invalid room session")
        return
    await websocket.accept()
    entry = (websocket, player["id"])
    connections.setdefault(room["code"], []).append(entry)
    try:
        await websocket.send_json({"type": "state", "state": public_state(room, player["id"])})
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        if room["code"] in connections:
            connections[room["code"]] = [item for item in connections[room["code"]] if item is not entry]
