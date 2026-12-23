"""Phase 1 list contract: chat, structured API, and persistent storage."""

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from api.saturn_api import app, saturn
from assistant_tools import list_tool


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(list_tool, "LISTS_FILE", str(tmp_path / "lists.json"))
    with TestClient(app) as client:
        yield client


def ask(client, text):
    return client.post("/api/query", json={"text": text}).json()["result"]


def snapshot(client):
    return {
        entry["name"]: entry["items"]
        for entry in client.get("/api/lists").json()["result"]["lists"]
    }


@pytest.mark.parametrize(("command", "expected"), [
    ("add milk, eggs and bread to my grocery list", ["milk", "eggs", "bread"]),
    ("add milk; eggs; bread to my grocery list", ["milk", "eggs", "bread"]),
    ("add milk\neggs\nbread to my grocery list", ["milk", "eggs", "bread"]),
    ('add "salt and pepper", "bread, rolls", and eggs to my grocery list',
     ["salt and pepper", "bread, rolls", "eggs"]),
    ('put “salt and pepper” and eggs on my grocery list', ["salt and pepper", "eggs"]),
    ('add "notes to my other list" and eggs to my grocery list',
     ["notes to my other list", "eggs"]),
    ("include eggs and bread in my grocery list", ["eggs", "bread"]),
    ("append eggs to the grocery list", ["eggs"]),
    ("add eggs to the list called grocery", ["eggs"]),
])
def test_multi_entry_chat(client, command, expected):
    assert ask(client, "create a grocery list")["success"]
    result = ask(client, command)
    assert result["success"]
    assert result["data"]["added"] == expected
    assert snapshot(client) == {"grocery": expected}


def test_partial_duplicate_and_missing_feedback(client):
    ask(client, "create a grocery list")
    ask(client, "add Milk to my grocery list")
    added = ask(client, "add milk, eggs, EGGS and bread to my grocery list")
    assert added["data"]["added"] == ["eggs", "bread"]
    assert added["data"]["skipped"] == ["milk", "EGGS"]
    assert "Already on the list" in added["response"]
    removed = ask(client, "take MILK and bananas off my grocery list")
    assert removed["data"]["removed"] == ["Milk"]
    assert removed["data"]["missing"] == ["bananas"]
    assert "Not found" in removed["response"]
    assert snapshot(client) == {"grocery": ["eggs", "bread"]}


@pytest.mark.parametrize("command", [
    'add "salt and pepper to my grocery list',
    "add milk,, eggs to my grocery list",
    "add milk to my grocery list and add eggs to my chores list",
    "add trip to Japan to grocery list",
])
def test_ambiguous_batch_is_not_applied(client, command):
    ask(client, "create a grocery list")
    ask(client, "create a chores list")
    result = ask(client, command)
    assert not result["success"]
    assert snapshot(client) == {"chores": [], "grocery": []}


@pytest.mark.parametrize("command", [
    "change eggs to oat milk on my grocery list",
    "replace eggs with oat milk in my grocery list",
    "edit eggs to oat milk on my grocery list",
    "update EGGS to oat milk in my grocery list",
])
def test_chat_edits_existing_item_in_place(client, command):
    ask(client, "create a grocery list")
    ask(client, "add milk, eggs, and bread to my grocery list")
    result = ask(client, command)
    assert result["success"]
    assert result["data"]["action"] == "update"
    assert snapshot(client) == {"grocery": ["milk", "oat milk", "bread"]}


def test_quote_edition_and_invalid_updates(client):
    ask(client, "create a grocery list")
    ask(client, 'add "salt and pepper" and milk to my grocery list')
    assert ask(client, 'replace "salt and pepper" with "oil and vinegar" in my grocery list')["success"]
    for command in (
        "change missing to eggs on my grocery list",
        "change milk to oil and vinegar on my grocery list",
        "change milk to cream on my missing list",
        "change milk to on my grocery list",
        "change milk to flight to Japan on my grocery list",
    ):
        assert not ask(client, command)["success"]
        assert snapshot(client) == {"grocery": ["oil and vinegar", "milk"]}
    assert ask(client, 'change milk to "flight to Japan" on my grocery list')["success"]


@pytest.mark.parametrize("command", [
    "read out my grocery list",
    "tell me what's in my grocery list",
    "show me the contents of my grocery list",
    "list my grocery list",
])
def test_natural_reading_commands(client, command):
    ask(client, "create a grocery list")
    ask(client, "add eggs to my grocery list")
    assert ask(client, command)["data"]["items"] == ["eggs"]


@pytest.mark.parametrize("query", [
    "What is a list?",
    "Make a list of good books",
    "Give me a list of ideas",
])
def test_general_list_requests_are_not_storage_commands(client, query):
    assert saturn._detect_domain(query) != "lists"
    assert snapshot(client) == {}


def test_batch_api_preserves_literal_values_and_cross_interface_edit(client):
    assert client.post("/api/lists", json={"name": "Research"}).json()["success"]
    path = "/api/lists/research/items"
    result = client.post(path, json={
        "items": ["R&D / notes", "bread, milk", "salt and pepper", "make coffee"]
    }).json()
    assert result["success"]
    assert result["result"]["data"]["items"] == [
        "R&D / notes", "bread, milk", "salt and pepper", "make coffee"
    ]
    assert ask(client, 'replace "bread, milk" with "coffee, tea" on my research list')["success"]
    edit = client.patch(path, json={"old_item": "R&D / notes", "item": "notes / paper"}).json()
    assert edit["success"]
    assert edit["result"]["items"][0] == "notes / paper"
    assert client.delete(path + "/" + quote("notes / paper", safe="")).json()["success"]
    assert snapshot(client) == {"research": ["coffee, tea", "salt and pepper", "make coffee"]}
    # A new client reads the very same persisted list.
    with TestClient(app) as another:
        assert snapshot(another) == snapshot(client)


@pytest.mark.parametrize("payload", [
    {},
    {"item": "one", "items": ["two"]},
    {"items": []},
    {"items": ["valid", "   "]},
    {"items": ["item"] * 101},
    {"item": " "},
])
def test_invalid_batch_request_cannot_partially_apply(client, payload):
    client.post("/api/lists", json={"name": "research"})
    result = client.post("/api/lists/research/items", json=payload)
    assert result.status_code == 422
    assert snapshot(client) == {"research": []}


def test_batch_requires_existing_list(client):
    response = client.post("/api/lists/research/items", json={"items": ["milk", "eggs"]}).json()
    assert not response["success"]
    assert "create it first" in response["result"]["response"]
    assert snapshot(client) == {}


def test_concurrent_batches_do_not_overwrite_each_other(client):
    list_tool.apply_list_operation("create", "research")
    def add_batch(batch):
        return list_tool.apply_list_operation(
            "add", "research", [f"{batch}-a", f"{batch}-b"]
        )
    with ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(add_batch, range(15)))
    assert all(result["success"] for result in results)
    assert set(snapshot(client)["research"]) == {
        f"{batch}-{suffix}" for batch in range(15) for suffix in ("a", "b")
    }


@pytest.mark.parametrize("invalid", ['{invalid', '[]', '{"research": "not a list"}'])
def test_corrupt_storage_is_not_overwritten(client, invalid):
    from pathlib import Path
    file = Path(list_tool.LISTS_FILE)
    file.write_text(invalid, encoding="utf-8")
    result = client.post("/api/lists", json={"name": "research"})
    assert result.status_code == 500
    assert file.read_text(encoding="utf-8") == invalid


def test_quoted_list_name(client):
    assert ask(client, 'create a "fusion and research" list')["success"]
    assert ask(client, 'add paper to my "fusion and research" list')["success"]
    assert ask(client, 'show my "fusion and research" list')["data"]["items"] == ["paper"]


def test_read_clear_and_delete_named_reference(client):
    assert ask(client, "create a list called chores")["success"]
    assert ask(client, "put tidy desk on the list named chores")["success"]
    assert ask(client, "show the list called chores")["data"]["items"] == ["tidy desk"]
    assert ask(client, "empty the list named chores")["success"]
    assert snapshot(client) == {"chores": []}
    assert ask(client, "delete the list called chores")["success"]
    assert snapshot(client) == {}


def test_unicode_casefold_is_consistent_for_add_edit_and_remove(client):
    ask(client, "create a grocery list")
    ask(client, "add Straße to my grocery list")
    duplicate = ask(client, "add STRASSE to my grocery list")
    assert duplicate["data"]["added"] == []
    result = ask(client, "remove STRASSE from my grocery list")
    assert result["data"]["removed"] == ["Straße"]
    assert snapshot(client) == {"grocery": []}


@pytest.mark.parametrize("item", ["..", ".", "notes / research", "https://example.com"])
def test_body_remove_never_interprets_item_as_a_url_path(client, item):
    client.post("/api/lists", json={"name": "research"})
    client.post("/api/lists/research/items", json={"items": ["keep", item]})
    result = client.post("/api/lists/research/items/remove", json={"item": item}).json()
    assert result["success"]
    assert snapshot(client) == {"research": ["keep"]}
