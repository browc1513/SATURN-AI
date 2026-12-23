"""Local, persistent Eisenhower matrices. No assistant/AI routing required."""
import json
from pathlib import Path
from uuid import uuid4

from assistant_tools.storage_tool import atomic_save_json, storage_transaction

MATRICES_FILE = Path(__file__).resolve().parent.parent / "data" / "saturn_matrices.json"
QUADRANTS = ("Q1", "Q2", "Q3", "Q4")


class MatrixStorageError(RuntimeError):
    """Invalid stored records; no operation should overwrite them."""


def _load():
    try:
        with MATRICES_FILE.open(encoding="utf-8") as file:
            matrices = json.load(file)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as error:
        raise MatrixStorageError("Matrix storage could not be read.") from error
    if not isinstance(matrices, list) or any(
        not isinstance(matrix, dict)
        or not isinstance(matrix.get("id"), str)
        or not isinstance(matrix.get("name"), str)
        or not isinstance(matrix.get("tasks"), list)
        or any(not isinstance(task, dict) or not isinstance(task.get("id"), str)
               or not isinstance(task.get("text"), str)
               or task.get("quadrant") not in QUADRANTS
               or not isinstance(task.get("completed"), bool)
               for task in matrix["tasks"])
        for matrix in matrices
    ):
        raise MatrixStorageError("Matrix storage has an invalid format.")
    return matrices


def _find(items, item_id):
    for item in items:
        if item["id"] == item_id:
            return item
    raise KeyError(item_id)


def _clean(value, maximum):
    value = value.strip()
    if not value or len(value) > maximum:
        raise ValueError(f"Enter between 1 and {maximum} characters.")
    return value


def _quadrant(value):
    if value not in QUADRANTS:
        raise ValueError("Invalid quadrant.")
    return value


def get_matrices():
    with storage_transaction(MATRICES_FILE):
        return _load()


def _change(operation):
    # Every change reads the latest state and saves atomically under one lock.
    with storage_transaction(MATRICES_FILE):
        matrices = _load()
        result = operation(matrices)
        atomic_save_json(MATRICES_FILE, matrices)
        return result


def create_matrix(name):
    matrix = {"id": uuid4().hex, "name": _clean(name, 100), "tasks": []}

    def operation(matrices):
        matrices.append(matrix)
        return matrix

    return _change(operation)


def rename_matrix(matrix_id, name):
    def operation(matrices):
        matrix = _find(matrices, matrix_id)
        matrix["name"] = _clean(name, 100)
        return matrix

    return _change(operation)


def delete_matrix(matrix_id):
    def operation(matrices):
        matrices.remove(_find(matrices, matrix_id))

    _change(operation)


def add_task(matrix_id, text, quadrant):
    def operation(matrices):
        matrix = _find(matrices, matrix_id)
        matrix["tasks"].append({
            "id": uuid4().hex,
            "text": _clean(text, 500),
            "quadrant": _quadrant(quadrant),
            "completed": False,
        })
        return matrix

    return _change(operation)


def update_task(matrix_id, task_id, *, text=None, quadrant=None, completed=None):
    def operation(matrices):
        matrix = _find(matrices, matrix_id)
        task = _find(matrix["tasks"], task_id)
        if text is not None:
            task["text"] = _clean(text, 500)
        if quadrant is not None:
            task["quadrant"] = _quadrant(quadrant)
        if completed is not None:
            if not isinstance(completed, bool):
                raise ValueError("Completed must be a boolean.")
            task["completed"] = completed
        return matrix

    return _change(operation)


def delete_task(matrix_id, task_id):
    def operation(matrices):
        matrix = _find(matrices, matrix_id)
        matrix["tasks"].remove(_find(matrix["tasks"], task_id))
        return matrix

    return _change(operation)
