"""Direct local API for matrix management."""
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from assistant_tools import eisenhower_tool as store

router = APIRouter(prefix="/api/matrices", tags=["Eisenhower matrices"])
Quadrant = Literal["Q1", "Q2", "Q3", "Q4"]


class MatrixName(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class TaskCreate(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    quadrant: Quadrant


class TaskUpdate(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=500)
    quadrant: Quadrant | None = None
    completed: bool | None = None


def _call(operation, *args, **kwargs):
    try:
        return operation(*args, **kwargs)
    except store.MatrixStorageError as exc:
        raise HTTPException(500, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(404, "Matrix or task not found.") from exc
    except ValueError as exc:
        # JSON decoding errors must not be treated as invalid task inputs.
        from json import JSONDecodeError
        if isinstance(exc, JSONDecodeError):
            raise HTTPException(500, "Matrix storage could not be read.") from exc
        raise HTTPException(422, str(exc)) from exc


@router.get("")
def get_matrices():
    return {"matrices": _call(store.get_matrices)}


@router.post("", status_code=201)
def create_matrix(request: MatrixName):
    return _call(store.create_matrix, request.name)


@router.patch("/{matrix_id}")
def rename_matrix(matrix_id: str, request: MatrixName):
    return _call(store.rename_matrix, matrix_id, request.name)


@router.delete("/{matrix_id}")
def delete_matrix(matrix_id: str):
    _call(store.delete_matrix, matrix_id)
    return {"success": True}


@router.post("/{matrix_id}/tasks", status_code=201)
def add_task(matrix_id: str, request: TaskCreate):
    return _call(store.add_task, matrix_id, request.text, request.quadrant)


@router.patch("/{matrix_id}/tasks/{task_id}")
def update_task(matrix_id: str, task_id: str, request: TaskUpdate):
    return _call(
        store.update_task, matrix_id, task_id,
        text=request.text, quadrant=request.quadrant, completed=request.completed,
    )


@router.delete("/{matrix_id}/tasks/{task_id}")
def delete_task(matrix_id: str, task_id: str):
    return _call(store.delete_task, matrix_id, task_id)
