from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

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


def choose_favorites(
    client: TestClient,
    code: str,
    credentials: list[dict],
    same: bool = False,
    categories: tuple[str, ...] | None = None,
):
    for index, credential in enumerate(credentials):
        value = f"Mango {index}" if same else f"thing-{index}"
        category = categories[index] if categories else "Animal"
        response = client.post(
            f"/api/rooms/{code}/favorites",
            headers=headers(credential),
            json={"favorite": value, "category": category},
        )
        assert response.status_code == 200
        ready = client.post(f"/api/rooms/{code}/ready", headers=headers(credential), json={"ready": True})
        assert ready.status_code == 200


def start_game(
    client: TestClient,
    code: str,
    credentials: list[dict],
    same: bool = False,
    categories: tuple[str, ...] | None = None,
):
    choose_favorites(client, code, credentials, same=same, categories=categories)
    response = client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0]))
    assert response.status_code == 200
    return response.json()["room"]


def assign_player_hand(room: dict, player_id: str, cards: list[tuple[str, str]]) -> None:
    player = next(member for member in room["players"] if member["id"] == player_id)
    all_card_ids = list(room["cards"])
    assigned_ids = all_card_ids[: len(cards)]
    other_players = [member for member in room["players"] if member["id"] != player_id]

    for member in room["players"]:
        member["hand"] = []
    for card_id, (category, value) in zip(assigned_ids, cards):
        room["cards"][card_id].update(
            {
                "category": category,
                "value": value,
                "emoji": main.CARD_EMOJI[category],
                "owner": player_id,
            }
        )
        player["hand"].append(card_id)
    for index, card_id in enumerate(all_card_ids[len(cards) :]):
        recipient = other_players[index % len(other_players)]
        recipient["hand"].append(card_id)
        room["cards"][card_id]["owner"] = recipient["id"]
    room["current_turn"] = player_id
    room["round_passers"] = []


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


def test_room_usernames_are_unique_case_insensitively_and_normalize_spaces(client: TestClient):
    created = client.post("/api/rooms", json={"name": "  Thiru   X  "})
    code = created.json()["room"]["code"]
    assert created.json()["room"]["players"][0]["name"] == "Thiru X"
    duplicate = client.post(f"/api/rooms/{code}/join", json={"name": " thiru x "})
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "Username already taken. Please choose another username."
    assert client.post(f"/api/rooms/{code}/join", json={"name": "Thiru"}).status_code == 201


def test_simultaneous_joins_cannot_claim_the_same_username(client: TestClient):
    created = client.post("/api/rooms", json={"name": "Host"})
    code = created.json()["room"]["code"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda name: client.post(
                    f"/api/rooms/{code}/join", json={"name": name}
                ),
                ("  Player   One ", "player one"),
            )
        )
    assert sorted(response.status_code for response in results) == [201, 409]


def test_one_favorite_is_required_and_start_requires_everyone_ready(client: TestClient):
    code, credentials = create_players(client)
    blank = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[0]),
        json={"favorite": "   "},
    )
    assert blank.status_code == 422
    missing_category = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[0]),
        json={"favorite": "Tiger"},
    )
    assert missing_category.status_code == 409
    assert missing_category.json()["detail"] == "Choose your category before choosing a favourite."
    assert client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0])).status_code == 409
    choose_favorites(client, code, credentials)
    assert client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0])).status_code == 200


def test_category_and_favorite_changes_are_validated_and_persisted(client: TestClient):
    code, credentials = create_players(client)
    assert client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[0]),
        json={"category": "Animal", "favorite": "Cow"},
    ).status_code == 200
    assert client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[1]),
        json={"category": "Hero", "favorite": "Cow"},
    ).status_code == 200

    duplicate_category = client.post(
        f"/api/rooms/{code}/category",
        headers=headers(credentials[1]),
        json={"category": "Animal"},
    )
    assert duplicate_category.status_code == 409
    assert duplicate_category.json()["detail"] == (
        "This category and favourite combination is already selected. Please choose another!"
    )

    changed_favorite = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[1]),
        json={"category": "Animal", "favorite": "Dog"},
    )
    assert changed_favorite.status_code == 200
    persisted = main.RoomStore(main.store.path).all()[0]
    selections = {
        player["id"]: (player["category"], player["favorite"])
        for player in persisted["players"]
    }
    assert selections[credentials[0]["player_id"]] == ("Animal", "Cow")
    assert selections[credentials[1]["player_id"]] == ("Animal", "Dog")


def test_category_and_favorite_combination_is_unique_and_can_be_released(client: TestClient):
    code, credentials = create_players(client)
    first = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[0]),
        json={"category": "Animal", "favorite": "  Cow  "},
    )
    assert first.status_code == 200
    different_category = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[1]),
        json={"category": "Hero", "favorite": "cOW"},
    )
    assert different_category.status_code == 200
    duplicate = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[2]),
        json={"category": "Animal", "favorite": " cOW "},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == (
        "This category and favourite combination is already selected. Please choose another!"
    )
    assert client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[2]),
        json={"category": "Animal", "favorite": "Dog"},
    ).status_code == 200
    removed = client.post(
        f"/api/rooms/{code}/players/{credentials[1]['player_id']}/remove",
        headers=headers(credentials[0]),
    )
    assert removed.status_code == 200
    released = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[2]),
        json={"category": "Hero", "favorite": "Cow"},
    )
    assert released.status_code == 200


def test_simultaneous_favorites_cannot_claim_the_same_value(client: TestClient):
    code, credentials = create_players(client)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda credential, value: client.post(
                    f"/api/rooms/{code}/favorites",
                    headers=headers(credential),
                    json={"category": "Animal", "favorite": value},
                ),
                credentials[:2],
                ("Mango", " mango "),
            )
        )
    assert sorted(response.status_code for response in results) == [200, 409]


def test_each_player_can_choose_their_own_category_and_category_locks_after_start(client: TestClient):
    code, credentials = create_players(client)
    changed = client.post(
        f"/api/rooms/{code}/category",
        headers=headers(credentials[1]),
        json={"category": "Hero"},
    )
    assert changed.status_code == 200
    assert changed.json()["room"]["players"][1]["category"] == "Hero"
    assert changed.json()["room"]["players"][0]["category"] is None
    updated = client.post(
        f"/api/rooms/{code}/category",
        headers=headers(credentials[2]),
        json={"category": "Fruit"},
    )
    assert updated.status_code == 200
    assert updated.json()["room"]["players"][2]["category"] == "Fruit"
    choose_favorites(client, code, credentials, categories=("Animal", "Hero", "Fruit"))
    started = client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0]))
    assert started.status_code == 200
    locked = client.post(
        f"/api/rooms/{code}/category",
        headers=headers(credentials[1]),
        json={"category": "Fruit"},
    )
    assert locked.status_code == 409
    assert locked.json()["detail"] == "The category is locked after the game starts."


def test_start_rejects_too_few_players(client: TestClient):
    code, credentials = create_players(client, ("Ari", "Bo"))
    choose_favorites(client, code, credentials)
    response = client.post(f"/api/rooms/{code}/start", headers=headers(credentials[0]))
    assert response.status_code == 409
    assert response.json()["detail"] == "SED needs 3–8 players."


def test_start_generates_and_fairly_distributes_all_cards(client: TestClient):
    code, credentials = create_players(client)
    categories = ("Animal", "Hero", "Fruit")
    room = start_game(client, code, credentials, categories=categories)
    assert sum(player["hand_count"] for player in room["players"]) == 9
    assert [player["hand_count"] for player in room["players"]] == [3, 3, 3]
    all_cards = list(main.rooms[code]["cards"].values())
    assert {
        (card["category"], card["value"])
        for card in all_cards
    } == {(category, f"thing-{index}") for index, category in enumerate(categories)}
    assert all(
        sum(card["category"] == category and card["value"] == f"thing-{index}" for card in all_cards) == 3
        for index, category in enumerate(categories)
    )
    authorized = client.get(f"/api/rooms/{code}", headers=headers(credentials[0])).json()["room"]
    other = client.get(f"/api/rooms/{code}", headers=headers(credentials[1])).json()["room"]
    assert len(authorized["hand"]) == 3
    assert all(card["category"] in categories for card in authorized["hand"])
    assert all(card["value"] in {"thing-0", "thing-1", "thing-2"} for card in authorized["hand"])
    assert other["hand"][0]["id"] not in {card["id"] for card in authorized["hand"]}
    assert "favorite" not in authorized["players"][0]
    assert "category" not in authorized["players"][0]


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


@pytest.mark.parametrize(
    ("cards", "expected_status"),
    [
        pytest.param([("Animal", "Cow")] * 3, 200, id="exact-three-matching"),
        pytest.param([("Animal", "Cow")] * 3 + [("Animal", "Dog")], 409, id="odd-card"),
        pytest.param(
            [("Animal", "Cow")] * 3 + [("Animal", "Dog"), ("Animal", "Cat")],
            409,
            id="two-extra-cards",
        ),
        pytest.param([("Animal", "Cow")] * 2, 409, id="fewer-than-three"),
        pytest.param(
            [("Animal", "Cow"), ("Animal", "Cow"), ("Animal", "Dog")],
            409,
            id="not-all-matching",
        ),
        pytest.param(
            [("Animal", "Cow"), ("Animal", "Cow"), ("Food", "Cow")],
            409,
            id="category-mismatch",
        ),
    ],
)
def test_sed_requires_exactly_three_cards_with_same_category_and_value(
    client: TestClient, cards: list[tuple[str, str]], expected_status: int
):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    room = main.rooms[code]
    assign_player_hand(room, credentials[0]["player_id"], cards)

    response = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0]))
    assert response.status_code == expected_status
    if expected_status == 409:
        assert room["players"][0]["active"] is True
        assert room["rankings"] == []


def test_extra_card_must_be_passed_and_passing_a_matching_card_stays_ineligible(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    room = main.rooms[code]
    assign_player_hand(
        room,
        credentials[0]["player_id"],
        [("Animal", "Cow")] * 3 + [("Animal", "Dog")],
    )
    player = room["players"][0]

    early_sed = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0]))
    assert early_sed.status_code == 409
    assert early_sed.json()["detail"] == "Pass your extra card before calling SED."

    passed = client.post(
        f"/api/rooms/{code}/pass",
        headers=headers(credentials[0]),
        json={"card_id": player["hand"][0]},
    )
    assert passed.status_code == 200
    assert len(player["hand"]) == 3
    wrong_card_sed = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0]))
    assert wrong_card_sed.status_code == 409
    assert wrong_card_sed.json()["detail"] == (
        "All three cards must have the same category and favourite to call SED."
    )


def test_passing_odd_card_enables_sed_and_broadcasts_persisted_result(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    room = main.rooms[code]
    assign_player_hand(
        room,
        credentials[0]["player_id"],
        [("Animal", "Cow")] * 3 + [("Animal", "Dog")],
    )
    player = room["players"][0]
    odd_card_id = player["hand"][-1]

    host_url = f"/api/rooms/{code}/ws?token={credentials[0]['token']}"
    recipient_url = f"/api/rooms/{code}/ws?token={credentials[1]['token']}"
    with client.websocket_connect(host_url) as host_socket:
        host_socket.receive_json()
        with client.websocket_connect(recipient_url) as recipient_socket:
            recipient_socket.receive_json()
            passed = client.post(
                f"/api/rooms/{code}/pass",
                headers=headers(credentials[0]),
                json={"card_id": odd_card_id},
            )
            assert passed.status_code == 200
            host_update = host_socket.receive_json()["state"]
            recipient_update = recipient_socket.receive_json()["state"]
            assert len(host_update["hand"]) == 3
            assert {(card["category"], card["value"]) for card in host_update["hand"]} == {
                ("Animal", "Cow")
            }
            assert odd_card_id in {card["id"] for card in recipient_update["hand"]}

            sed = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0]))
            assert sed.status_code == 200
            assert sed.json()["room"]["rankings"][0]["player_id"] == credentials[0]["player_id"]
            host_finished = host_socket.receive_json()["state"]
            recipient_finished = recipient_socket.receive_json()["state"]
            assert host_finished["hand"] == []
            assert recipient_finished["rankings"][0]["name"] == "Ari"

    persisted = main.RoomStore(main.store.path).all()[0]
    assert persisted["players"][0]["active"] is False
    assert persisted["players"][0]["hand"] == []
    assert persisted["rankings"][0]["position"] == 1


def test_sed_eligibility_is_independent_for_each_player(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    room = main.rooms[code]
    first, second, third = room["players"]
    for card_id in first["hand"]:
        room["cards"][card_id].update(category="Animal", value="Cow")
    extra_card_id = third["hand"].pop()
    second["hand"].append(extra_card_id)
    for card_id in second["hand"][:3]:
        room["cards"][card_id].update(category="Animal", value="Dog")
    room["cards"][extra_card_id].update(category="Animal", value="Cat", owner=second["id"])

    first_sed = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[0]))
    second_early_sed = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[1]))
    assert first_sed.status_code == 200
    assert second_early_sed.status_code == 409

    passed = client.post(
        f"/api/rooms/{code}/pass",
        headers=headers(credentials[1]),
        json={"card_id": extra_card_id},
    )
    assert passed.status_code == 200
    second_sed = client.post(f"/api/rooms/{code}/sed", headers=headers(credentials[1]))
    assert second_sed.status_code == 200
    assert [entry["player_id"] for entry in second_sed.json()["room"]["rankings"][:2]] == [
        credentials[0]["player_id"],
        credentials[1]["player_id"],
    ]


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
    for card_id in main.rooms[code]["players"][0]["hand"]:
        main.rooms[code]["cards"][card_id]["value"] = "Mango 0"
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
    passed_extra = client.post(
        f"/api/rooms/{code}/pass",
        headers=headers(credentials[1]),
        json={"card_id": current_player["hand"][0]},
    )
    assert passed_extra.status_code == 200
    assert len(current_player["hand"]) == 3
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
        with client.websocket_connect(f"/api/rooms/{code}/ws?token={credentials[1]['token']}") as second_socket:
            second_socket.receive_json()
            client.post(
                f"/api/rooms/{code}/category",
                headers=headers(credentials[1]),
                json={"category": "Hero"},
            )
            category_updates = [websocket.receive_json(), second_socket.receive_json()]
            assert all(update["state"]["players"][1]["category"] == "Hero" for update in category_updates)
            client.post(
                f"/api/rooms/{code}/favorites",
                headers=headers(credentials[1]),
                json={"category": "Hero", "favorite": "Tiger"},
            )
            selection_updates = [websocket.receive_json(), second_socket.receive_json()]
            assert all(update["type"] == "state" for update in selection_updates)
            assert all(update["state"]["players"][1]["has_favorites"] is True for update in selection_updates)
            assert all(update["state"]["players"][1]["favorite"] == "Tiger" for update in selection_updates)


def test_host_removal_closes_player_socket_invalidates_token_and_broadcasts(client: TestClient):
    code, credentials = create_players(client)
    host_url = f"/api/rooms/{code}/ws?token={credentials[0]['token']}"
    removed_url = f"/api/rooms/{code}/ws?token={credentials[1]['token']}"
    survivor_url = f"/api/rooms/{code}/ws?token={credentials[2]['token']}"
    with client.websocket_connect(host_url) as host_socket:
        host_socket.receive_json()
        with client.websocket_connect(removed_url) as removed_socket:
            removed_socket.receive_json()
            with client.websocket_connect(survivor_url) as survivor_socket:
                survivor_socket.receive_json()
                response = client.post(
                    f"/api/rooms/{code}/players/{credentials[1]['player_id']}/remove",
                    headers=headers(credentials[0]),
                )
                assert response.status_code == 200
                assert [p["name"] for p in response.json()["room"]["players"]] == ["Ari", "Cleo"]
                assert host_socket.receive_json()["state"]["players"] == response.json()["room"]["players"]
                assert survivor_socket.receive_json()["state"]["players"] == response.json()["room"]["players"]
                with pytest.raises(WebSocketDisconnect) as disconnect:
                    removed_socket.receive_json()
                assert disconnect.value.code == 4403
    assert client.get(f"/api/rooms/{code}", headers=headers(credentials[1])).status_code == 401
    with pytest.raises(WebSocketDisconnect) as reconnect:
        with client.websocket_connect(removed_url):
            pass
    assert reconnect.value.code == 4401


def test_only_host_can_remove_and_host_cannot_remove_themselves(client: TestClient):
    code, credentials = create_players(client)
    not_host = client.post(
        f"/api/rooms/{code}/players/{credentials[2]['player_id']}/remove",
        headers=headers(credentials[1]),
    )
    assert not_host.status_code == 403
    self_remove = client.post(
        f"/api/rooms/{code}/players/{credentials[0]['player_id']}/remove",
        headers=headers(credentials[0]),
    )
    assert self_remove.status_code == 409
    assert len(main.rooms[code]["players"]) == 3


def test_host_can_leave_favorite_is_released_and_host_transfers(client: TestClient):
    code, credentials = create_players(client)
    assert client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(credentials[0]),
        json={"category": "Animal", "favorite": "  Vijay  "},
    ).status_code == 200

    host_url = f"/api/rooms/{code}/ws?token={credentials[0]['token']}"
    successor_url = f"/api/rooms/{code}/ws?token={credentials[1]['token']}"
    with client.websocket_connect(host_url) as host_socket:
        host_socket.receive_json()
        with client.websocket_connect(successor_url) as successor_socket:
            successor_socket.receive_json()
            left = client.post(f"/api/rooms/{code}/leave", headers=headers(credentials[0]))
            assert left.status_code == 200
            assert left.json() == {"left": True, "host_id": credentials[1]["player_id"]}
            updated_state = successor_socket.receive_json()["state"]
            assert updated_state["host_id"] == credentials[1]["player_id"]
            with pytest.raises(WebSocketDisconnect) as disconnect:
                host_socket.receive_json()
            assert disconnect.value.code == 4402
    assert main.rooms[code]["host_id"] == credentials[1]["player_id"]
    assert client.get(f"/api/rooms/{code}", headers=headers(credentials[0])).status_code == 401

    returned = client.post(f"/api/rooms/{code}/join", json={"name": "Ari"})
    assert returned.status_code == 201
    reclaimed = client.post(
        f"/api/rooms/{code}/favorites",
        headers=headers(returned.json()),
        json={"category": "Animal", "favorite": "vijay"},
    )
    assert reclaimed.status_code == 200
    category = client.post(
        f"/api/rooms/{code}/category",
        headers=headers(credentials[1]),
        json={"category": "Hero"},
    )
    assert category.status_code == 200


def test_player_can_leave_during_game_and_room_deletes_when_empty(client: TestClient):
    code, credentials = create_players(client, ("Ari", "Bo", "Cleo", "Dev"))
    game = start_game(client, code, credentials)
    target_id = game["current_turn"]
    target = next(credential for credential in credentials if credential["player_id"] == target_id)
    target_cards = set(main.rooms[code]["players"][
        next(index for index, member in enumerate(main.rooms[code]["players"]) if member["id"] == target_id)
    ]["hand"])

    left = client.post(f"/api/rooms/{code}/leave", headers=headers(target))
    assert left.status_code == 200
    assert target_id not in {player["id"] for player in main.rooms[code]["players"]}
    assert not (target_cards & main.rooms[code]["cards"].keys())
    assert client.get(f"/api/rooms/{code}", headers=headers(target)).status_code == 401

    for credential in credentials:
        if credential["player_id"] in {player["id"] for player in main.rooms[code]["players"]}:
            response = client.post(f"/api/rooms/{code}/leave", headers=headers(credential))
            assert response.status_code == 200
    assert code not in main.rooms
    assert main.store.all() == []
    assert client.get(f"/api/rooms/{code}", headers=headers(credentials[1])).status_code == 404


def test_same_device_host_ends_room_and_other_local_players_cannot_end_it(client: TestClient):
    code, credentials = create_players(client, mode="local")
    non_host = client.post(f"/api/rooms/{code}/leave", headers=headers(credentials[1]))
    assert non_host.status_code == 403

    ended = client.post(f"/api/rooms/{code}/leave", headers=headers(credentials[0]))
    assert ended.status_code == 200
    assert ended.json() == {"left": True, "host_id": None}
    assert code not in main.rooms
    assert main.store.all() == []


def test_removing_current_player_midgame_discards_their_cards_and_advances_turn(client: TestClient):
    code, credentials = create_players(client, ("Ari", "Bo", "Cleo", "Dev"))
    start_game(client, code, credentials)
    passed_card = client.get(
        f"/api/rooms/{code}", headers=headers(credentials[0])
    ).json()["room"]["hand"][0]["id"]
    assert client.post(
        f"/api/rooms/{code}/pass",
        headers=headers(credentials[0]),
        json={"card_id": passed_card},
    ).status_code == 200
    before_cards = len(main.rooms[code]["cards"])
    removed_count = len(main.rooms[code]["players"][1]["hand"])
    response = client.post(
        f"/api/rooms/{code}/players/{credentials[1]['player_id']}/remove",
        headers=headers(credentials[0]),
    )
    assert response.status_code == 200
    state = response.json()["room"]
    assert state["status"] == "game"
    assert state["current_turn"] == credentials[2]["player_id"]
    assert state["category"] == "Animal"
    assert len(main.rooms[code]["cards"]) == before_cards - removed_count
    assert passed_card not in main.rooms[code]["cards"]
    assert credentials[1]["player_id"] not in main.rooms[code]["round_passers"]
    persisted = main.RoomStore(main.store.path).all()[0]
    assert all(player["id"] != credentials[1]["player_id"] for player in persisted["players"])


def test_game_state_survives_database_store_reload(client: TestClient):
    code, credentials = create_players(client)
    start_game(client, code, credentials)
    reloaded = main.RoomStore(main.store.path).all()
    assert len(reloaded) == 1
    assert reloaded[0]["status"] == "game"
    assert sum(len(player["hand"]) for player in reloaded[0]["players"]) == 9
    assert all("token" not in player for player in reloaded[0]["players"])
    assert all(credential["token"] not in str(reloaded[0]) for credential in credentials)


def test_legacy_persisted_rooms_migrate_without_changing_dealt_cards(client: TestClient):
    legacy = {
        "code": "OLD22",
        "mode": "multiplayer",
        "status": "game",
        "host_id": "host",
        "direction": "clockwise",
        "players": [
            {
                "id": "host",
                "token_hash": "hash",
                "name": "Ari",
                "avatar": "🧑",
                "ready": True,
                "active": True,
                "favorites": [
                    {"category": "Hero", "value": "Vijay"},
                    {"category": "Fruit", "value": "Mango"},
                    {"category": "Food", "value": "Pizza"},
                ],
                "hand": ["dealt-card"],
            }
        ],
        "cards": {"dealt-card": {"id": "dealt-card", "category": "Fruit", "value": "Mango"}},
        "current_turn": "host",
        "round": 1,
        "rankings": [],
        "last_event": None,
    }
    main.store.save(legacy)
    migrated = main.RoomStore(main.store.path).all()[0]
    assert migrated["category"] == "Hero"
    assert migrated["players"][0]["favorite"] == "Vijay"
    assert migrated["players"][0]["category"] == "Hero"
    assert "favorites" not in migrated["players"][0]
    assert migrated["cards"]["dealt-card"]["value"] == "Mango"
    assert migrated["players"][0]["hand"] == ["dealt-card"]
