from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main, "store", main.RoomStore(tmp_path / "sed-test.sqlite3"))
    main.rooms.clear()
    main.connections.clear()
    with TestClient(main.app) as test_client:
        yield test_client
    main.rooms.clear()
    main.connections.clear()


def create_players(
    client: TestClient,
    names: tuple[str, ...] = ("Ari", "Bo", "Cleo"),
    mode: str = "multiplayer",
):
    created = client.post("/api/rooms", json={"name": names[0], "mode": mode})
    assert created.status_code == 201
    credentials = [created.json()]
    code = created.json()["room"]["code"]
    for name in names[1:]:
        joined = client.post(f"/api/rooms/{code}/join", json={"name": name})
        assert joined.status_code == 201
        credentials.append(joined.json())
    return code, credentials


def headers(credential: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {credential['token']}"}


def choose_favorites(client: TestClient, code: str, credentials: list[dict], same: bool = False):
    for index, credential in enumerate(credentials):
        values = ["Mango"] * 3 if same else [f"thing-{index}-{n}" for n in range(3)]
        response = client.post(
            f"/api/rooms/{code}/favorites",
            headers=headers(credential),
            json={"favorites": [{"category": "Fruit", "value": value} for value in values]},
        )
        assert response.status_code == 200
        ready = client.post(f"/api/rooms/{code}/ready", headers=headers(credential), json={"ready": True})
        assert ready.status_code == 200


def start_game(client: TestClient, code: str, credentials: list[dict], same: bool = False):
    choose_favorites(client, code, credentials, same=same)
    response = client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0]))
    assert response.status_code == 200
    return response.json()["room"]


def test_room_creation_join_limit_and_session_authorization(client: TestClient):
    code, credentials = create_players(client)
    assert len(code) == 5
    authorized_state = client.get(f"/api/rooms/{code}", headers=headers(credentials[1]))
    assert authorized_state.status_code == 200
    assert authorized_state.headers["cache-control"] == "no-store"
    for number in range(5):
        assert client.post(f"/api/rooms/{code}/join", json={"name": f"Guest {number}"}).status_code == 201
    full = client.post(f"/api/rooms/{code}/join", json={"name": "Too many"})
    assert full.status_code == 409
    assert client.get(f"/api/rooms/{code}").status_code == 401
    assert client.get("/api/health").json()["status"] == "ok"


def test_favorites_are_exactly_three_and_start_requires_everyone_ready(client: TestClient):
    code, credentials = create_players(client)
    bad = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[0]),
        json={"favorites": [{"category": "Fruit", "value": "Mango"}]},
    )
    assert bad.status_code == 422
    assert client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0])).status_code == 409
    choose_favorites(client, code, credentials)
    assert client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0])).status_code == 200


def test_start_rejects_too_few_players(client: TestClient):
    code, credentials = create_players(client, ("Ari", "Bo"))
    choose_favorites(client, code, credentials)
    response = client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0]))
    assert response.status_code == 409
    assert response.json()["detail"] == "SED needs 3–8 players."


def test_start_generates_and_fairly_distributes_all_cards(client: TestClient):
    code, credentials = create_players(client)
    room = start_game(client, code, credentials)
    assert sum(player["hand_count"] for player in room["players"]) == 9
    assert [player["hand_count"] for player in room["players"]] == [3, 3, 3]
    authorized = client.get(f"/api/rooms/{code}", headers=headers(credentials[0])).json()["room"]
    other = client.get(f"/api/rooms/{code}", headers=headers(credentials[1])).json()["room"]
    assert len(authorized["hand"]) == 3
    assert other["hand"][0]["id"] not in {card["id"] for card in authorized["hand"]}
    assert "favorites" not in authorized["players"][0]


def test_passing_is_turn_validated_single_card_and_persisted(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    first = client.get(f"/api/rooms/{code}", headers=headers(credentials[0])).json()["room"]
    card_id = first["hand"][0]["id"]
    invalid_turn = client.post(
        f"/api/rooms/{code}/pass", headers=headers(credentials[1]), json={"card_id": card_id}
    )
    assert invalid_turn.status_code == 409
    invalid_card = client.post(
        f"/api/rooms/{code}/pass", headers=headers(credentials[0]), json={"card_id": "not-owned"}
    )
    assert invalid_card.status_code == 403
    passed = client.post(
        f"/api/rooms/{code}/pass", headers=headers(credentials[0]), json={"card_id": card_id}
    )
    assert passed.status_code == 200
    assert [player["hand_count"] for player in passed.json()["room"]["players"]] == [2, 4, 3]
    duplicate = client.post(
        f"/api/rooms/{code}/pass", headers=headers(credentials[0]), json={"card_id": card_id}
    )
    assert duplicate.status_code == 409
    reloaded = main.RoomStore(main.store.path).all()[0]
    assert reloaded["cards"][card_id]["owner"] == credentials[1]["player_id"]


def test_invalid_sed_then_three_matches_remove_exactly_three_and_rank_players(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    invalid = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0]))
    assert invalid.status_code == 409
    room = main.rooms[code]
    winner = room["players"][0]
    for card_id in winner["hand"]:
        room["cards"][card_id]["category"] = "Fruit"
        room["cards"][card_id]["value"] = "Mango"
    before = len(room["cards"])
    first = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0]))
    assert first.status_code == 200
    assert len(main.rooms[code]["cards"]) == before - 3
    assert first.json()["room"]["rankings"][0]["position"] == 1
    second_player = room["players"][1]
    for card_id in second_player["hand"]:
        room["cards"][card_id]["category"] = "Food"
        room["cards"][card_id]["value"] = "Pizza"
    second = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[1]))
    assert second.status_code == 200
    final = second.json()["room"]
    assert final["status"] == "finished"
    assert [entry["position"] for entry in final["rankings"]] == [1, 2, 3]
    assert final["rankings"][-1]["name"] == "Cleo"


def test_repeated_sed_calls_and_finished_players_are_rejected(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials, same=True)
    assert client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0])).status_code == 200
    assert client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0])).status_code == 403


def test_remaining_players_can_continue_passing_after_a_winner_finishes(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    room = main.rooms[code]
    first_player = room["players"][0]
    for card_id in first_player["hand"]:
        room["cards"][card_id]["category"] = "Custom"
        room["cards"][card_id]["value"] = "Lucky star"
    before = sum(len(player["hand"]) for player in room["players"])
    assert client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0])).status_code == 200
    current = client.get(f"/api/rooms/{code}", headers=headers(credentials[1])).json()["room"]
    assert current["status"] == "game"
    assert current["current_turn"] == credentials[1]["player_id"]
    card_id = current["hand"][0]["id"]
    moved = client.post(
        f"/api/rooms/{code}/pass", headers=headers(credentials[1]), json={"card_id": card_id}
    )
    assert moved.status_code == 200
    assert sum(player["hand_count"] for player in moved.json()["room"]["players"]) == before - 3
    assert main.rooms[code]["cards"][card_id]["owner"] == credentials[2]["player_id"]


def test_sed_during_turn_skips_players_who_already_passed(client: TestClient):
    code, credentials = create_players(client, ("Ari", "Bo", "Cleo", "Dev"))
    start_game(client, code, credentials)
    first_hand = client.get(f"/api/rooms/{code}", headers=headers(credentials[0])).json()["room"]["hand"]
    passed = client.post(
        f"/api/rooms/{code}/pass",
        headers=headers(credentials[0]),
        json={"card_id": first_hand[0]["id"]},
    )
    assert passed.status_code == 200
    room = main.rooms[code]
    current_player = room["players"][1]
    for card_id in current_player["hand"]:
        room["cards"][card_id]["category"] = "Fruit"
        room["cards"][card_id]["value"] = "Mango"
    sed = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[1]))
    assert sed.status_code == 200
    assert sed.json()["room"]["current_turn"] == credentials[2]["player_id"]
    assert room["round_passers"] == [credentials[0]["player_id"]]


def test_same_device_room_uses_the_same_authoritative_private_hands(client: TestClient):
    code, credentials = create_players(client, mode="local")
    room = start_game(client, code, credentials)
    assert room["mode"] == "local"
    first = client.get(f"/api/rooms/{code}", headers=headers(credentials[0])).json()["room"]
    second = client.get(f"/api/rooms/{code}", headers=headers(credentials[1])).json()["room"]
    assert len(first["hand"]) == len(second["hand"]) == 3
    assert set(card["id"] for card in first["hand"]).isdisjoint(card["id"] for card in second["hand"])


def test_direction_host_controls_and_game_reset(client: TestClient):
    code, credentials = create_players(client)
    forbidden = client.post(
        f"/api/rooms/{code}/direction",
        headers=headers(credentials[1]),
        json={"direction": "anticlockwise"},
    )
    assert forbidden.status_code == 403
    changed = client.post(
        f"/api/rooms/{code}/direction",
        headers=headers(credentials[0]),
        json={"direction": "anticlockwise"},
    )
    assert changed.json()["room"]["direction"] == "anticlockwise"
    start_game(client, code, credentials)
    reset = client.post(f"/api/rooms/{code}/reset", headers=headers(credentials[0]))
    assert reset.status_code == 200
    assert reset.json()["room"]["status"] == "lobby"


def test_websocket_receives_authorized_live_room_updates(client: TestClient):
    code, credentials = create_players(client)
    with client.websocket_connect(f"/api/rooms/{code}/ws?token={credentials[0]['token']}") as websocket:
        initial = websocket.receive_json()
        assert initial["type"] == "state"
        assert len(initial["state"]["hand"]) == 0
        client.post(
            f"/api/rooms/{code}/favorites",
            headers=headers(credentials[0]),
            json={"favorites": [{"category": "Animal", "value": "Tiger"}] * 3},
        )
        updated = websocket.receive_json()
        assert updated["type"] == "state"
        assert updated["state"]["players"][0]["has_favorites"] is True


def test_game_state_survives_database_store_reload(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    reloaded = main.RoomStore(main.store.path).all()
    assert len(reloaded) == 1
    assert reloaded[0]["status"] == "game"
    assert sum(len(player["hand"]) for player in reloaded[0]["players"]) == 9
    assert all("token" not in player for player in reloaded[0]["players"])
    assert all(credential["token"] not in str(reloaded[0]) for credential in credentials)
