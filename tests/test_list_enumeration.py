"""Regression tests for natural list enumeration and separate spoken output."""

import pytest

from api import saturn_api
from assistant_tools import list_tool


@pytest.fixture
def isolated_lists(tmp_path, monkeypatch):
    monkeypatch.setattr(
        list_tool, "LISTS_FILE", str(tmp_path / "saturn_lists.json")
    )


@pytest.mark.parametrize(
    ("names", "expected"),
    [
        ([], "You don't have any lists yet."),
        (["grocery"], "Your only list is Grocery."),
        (["research", "grocery"], "Your lists are: Grocery and Research."),
        (
            ["tasks", "research", "grocery"],
            "Your lists are: Grocery, Research, and Tasks.",
        ),
    ],
)
def test_enumerate_existing_lists(isolated_lists, names, expected):
    for name in names:
        list_tool.handle_list_query(f"create a {name} list")
    result = list_tool.handle_list_query("What lists do I have?")
    assert result["response"] == expected
    assert [entry["name"] for entry in result["lists"]] == sorted(names)


@pytest.mark.parametrize(
    ("command", "display", "spoken"),
    [
        (None, "Your Grocery list is empty.", "Your Grocery list is empty."),
        ("milk", "Grocery list:\n1. milk", "Your Grocery list contains milk."),
        (
            "milk and eggs",
            "Grocery list:\n1. milk\n2. eggs",
            "Your Grocery list contains milk and eggs.",
        ),
        (
            "milk, eggs, and bread",
            "Grocery list:\n1. milk\n2. eggs\n3. bread",
            "Your Grocery list contains milk, eggs, and bread.",
        ),
    ],
)
def test_list_display_and_speech(isolated_lists, command, display, spoken):
    list_tool.handle_list_query("create a grocery list")
    if command is not None:
        list_tool.handle_list_query(f"add {command} to my grocery list")

    result = list_tool.handle_list_query("show my grocery list")
    assert result["response"] == display
    assert result["speech_text"] == spoken


def test_add_and_remove_confirmations(isolated_lists):
    list_tool.handle_list_query("create a grocery list")
    added = list_tool.handle_list_query(
        "add milk, eggs, and bread to my grocery list"
    )
    assert added["response"] == "I added milk, eggs, and bread to your Grocery list."
    removed = list_tool.handle_list_query("remove eggs and bread from my grocery list")
    assert removed["response"] == "I removed eggs and bread from your Grocery list."
    assert removed["items"] == ["milk"]


def test_query_api_preserves_numbered_display_and_natural_speech(isolated_lists):
    list_tool.handle_list_query("create a grocery list")
    list_tool.handle_list_query("add milk and eggs to my grocery list")
    result = saturn_api.query_saturn(
        saturn_api.QueryRequest(text="show my grocery list")
    )
    assert result["result"]["domain"] == "lists"
    assert result["display_text"] == "Grocery list:\n1. milk\n2. eggs"
    assert result["speech_text"] == "Your Grocery list contains milk and eggs."
    assert result["result"]["data"]["items"] == ["milk", "eggs"]
