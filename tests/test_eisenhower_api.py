"""Exercise the real storage and matrix HTTP router in isolation."""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.eisenhower_api import router
from assistant_tools import eisenhower_tool as store


def make_client():
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "MATRICES_FILE", tmp_path / "matrices.json")
    return make_client()


def test_matrix_and_task_lifecycle(client):
    base = "/api/matrices"
    assert client.get(base).json() == {"matrices": []}
    research = client.post(base, json={"name": "Research"}).json()
    school = client.post(base, json={"name": "School"}).json()
    assert research["id"] != school["id"]
    path = base + "/" + research["id"]
    for quadrant in store.QUADRANTS:
        response = client.post(path + "/tasks", json={"text": quadrant, "quadrant": quadrant})
        assert response.status_code == 201
    task = response.json()["tasks"][0]
    task_path = path + "/tasks/" + task["id"]
    response = client.patch(task_path, json={"text": "Read paper", "quadrant": "Q2", "completed": True})
    assert response.status_code == 200
    assert response.json()["tasks"][0] == {
        "id": task["id"], "text": "Read paper", "quadrant": "Q2", "completed": True,
    }
    # Recreate the application/client: data is read from disk, not a global cache.
    reopened = make_client()
    matrices = reopened.get(base).json()["matrices"]
    assert matrices[0]["tasks"][0]["completed"]
    assert matrices[1]["tasks"] == []
    result = reopened.patch(task_path, json={"completed": False}).json()
    assert not result["tasks"][0]["completed"]
    assert reopened.patch(path, json={"name": "Fusion Research"}).json()["name"] == "Fusion Research"
    assert len(reopened.delete(task_path).json()["tasks"]) == 3
    assert reopened.delete(path).status_code == 200
    assert make_client().get(base).json()["matrices"] == [school]


@pytest.mark.parametrize("body", [{"name": " "}, {"name": ""}, {"name": "a" * 101}])
def test_reject_empty_or_long_matrix_name(client, body):
    assert client.post("/api/matrices", json=body).status_code == 422
    assert client.get("/api/matrices").json()["matrices"] == []


def test_missing_and_invalid_task(client):
    base = "/api/matrices"
    assert client.delete(base + "/missing").status_code == 404
    matrix = client.post(base, json={"name": "To-Do"}).json()
    path = base + "/" + matrix["id"] + "/tasks"
    assert client.post(path, json={"text": "Task", "quadrant": "Q5"}).status_code == 422
    assert client.post(path, json={"text": " ", "quadrant": "Q1"}).status_code == 422
    assert client.patch(path + "/missing", json={"completed": True}).status_code == 404
    assert client.get(base).json()["matrices"][0]["tasks"] == []


def test_concurrent_additions_do_not_lose_writes(client):
    matrix = store.create_matrix("Concurrent")
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda i: store.add_task(matrix["id"], str(i), "Q1"), range(20)))
    assert {task["text"] for task in store.get_matrices()[0]["tasks"]} == {str(i) for i in range(20)}


def test_corrupt_storage_is_not_overwritten(client):
    store.MATRICES_FILE.write_text("{invalid", encoding="utf-8")
    response = client.post("/api/matrices", json={"name": "Test"})
    assert response.status_code == 500
    assert store.MATRICES_FILE.read_text(encoding="utf-8") == "{invalid"
