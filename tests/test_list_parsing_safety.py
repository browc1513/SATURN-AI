"""Regression coverage for explicit list creation and literal API inputs."""

from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from api.saturn_api import app
from assistant_tools import list_tool


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(list_tool, "LISTS_FILE", str(tmp_path / "lists.json"))
    return TestClient(app)


def query(client, text):
    return client.post("/api/query", json={"text": text}).json()["result"]


def lists(client):
    return {
        entry["name"]: entry["items"]
        for entry in client.get("/api/lists").json()["result"]["lists"]
    }


@pytest.mark.parametrize("command", [
    "create a list",
    "make a new list",
    "create a list called",
    "create a list of good books",
    "create a grocery list and a chores list",
    "don't create a ghost list",
    "could you explain how to create a grocery list",
    "add milk to my list",
    "add milk to grocery",
    "add to my grocery list",
    "add milk to my grocery list later",
])
def test_malformed_commands_do_not_create_or_change_lists(client, command):
    assert query(client, "create a grocery list")["success"]
    assert query(client, "add eggs to my grocery list")["success"]
    result = query(client, command)
    assert not result["success"]
    assert lists(client) == {"grocery": ["eggs"]}


def test_typo_does_not_create_list(client):
    assert query(client, "create a grocery list")["success"]
    result = query(client, "add milk to my grocry list")
    assert not result["success"]
    assert "create it first" in result["response"]
    assert lists(client) == {"grocery": []}
    assert query(client, "add milk to my grocery list")["success"]


@pytest.mark.parametrize("item", [
    "make coffee",
    "create a presentation",
    "call to action",
    "delete old notes",
    "clear the desk",
    "check what time is it",
    "add numbers to a worksheet",
])
def test_command_words_inside_chat_items_are_literal(client, item):
    assert query(client, "create a chores list")["success"]
    result = query(client, f"add {item} to my chores list")
    assert result["success"]
    assert lists(client) == {"chores": [item]}


def test_polite_and_named_list_commands(client):
    assert query(client, "Could you create a new list called places to visit?")["success"]
    assert query(client, "Please add Kyoto to my places to visit list.")["success"]
    result = query(client, "What’s on my places to visit list?")
    assert result["data"]["items"] == ["Kyoto"]
    assert query(client, "delete Kyoto from my places to visit list")["success"]
    assert lists(client) == {"places to visit": []}


def test_api_requires_explicit_creation_and_preserves_shape(client):
    result = client.post("/api/lists/chores/items", json={"item": "Buy milk"}).json()
    assert not result["success"]
    assert result["result"]["data"]["error"] == "List does not exist."
    assert lists(client) == {}
    assert client.post("/api/lists", json={"name": "chores"}).json()["success"]
    result = client.post("/api/lists/chores/items", json={"item": "Buy milk"}).json()
    assert result["success"]
    assert result["result"]["domain"] == "lists"
    assert result["result"]["data"]["items"] == ["Buy milk"]


@pytest.mark.parametrize("name", ["", "  ", "list", "my", "?!"])
def test_api_rejects_unnamed_lists(client, name):
    result = client.post("/api/lists", json={"name": name}).json()
    assert not result["success"]
    assert lists(client) == {}


@pytest.mark.parametrize("item", [
    "create a ghost list",
    "milk and eggs",
    "bread, milk",
    "add bread to my grocery list",
    "remove something from my grocery list",
    "make coffee",
    "call to action",
])
def test_structured_item_is_not_parsed_as_a_command(client, item):
    assert client.post("/api/lists", json={"name": "chores"}).json()["success"]
    assert client.post("/api/lists", json={"name": "grocery"}).json()["success"]
    result = client.post("/api/lists/chores/items", json={"item": item}).json()
    assert result["success"]
    assert lists(client) == {"chores": [item], "grocery": []}
    removed = client.delete(f"/api/lists/chores/items/{quote(item, safe='')}").json()
    assert removed["success"]
    assert lists(client) == {"chores": [], "grocery": []}


def test_structured_list_name_can_contain_action_words(client):
    name = "Make Plans"
    assert client.post("/api/lists", json={"name": name}).json()["success"]
    path = f"/api/lists/{quote(name, safe='')}"
    assert client.post(path + "/items", json={"item": "research"}).json()["success"]
    assert client.get(path).json()["result"]["data"]["items"] == ["research"]
    assert client.delete(path + "/items").json()["success"]
    assert client.delete(path).json()["success"]
    assert lists(client) == {}
