from pathlib import Path
import threading
from core.cancellation import CancellationToken, cancellation_scope
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from api.eisenhower_api import router as eisenhower_router
from assistant_tools.alarm_tones import (
    DEFAULT_ALARM_TONE_NAME,
    list_alarm_tones,
    resolve_alarm_tone,
)
from assistant_tools.list_tool import (
    apply_list_operation,
    get_all_lists,
    update_list_item,
)
from core.saturn_instance import get_saturn
from voice.speech_format import spoken_response


app = FastAPI(
    title="S.A.T.U.R.N. API",
    description="Local API for the S.A.T.U.R.N. assistant.",
    version="0.4.0",
)

app.include_router(eisenhower_router)


# The API may create, view, and cancel alarms, but it must not
# own alarm firing. The voice/runtime SATURN process owns the
# background alarm monitor.
saturn = get_saturn(start_alarm_monitor=False)


PWA_DIR = Path(__file__).resolve().parent.parent / "pwa"

@app.get("/app/service-worker.js")
def service_worker():
    return FileResponse(
        PWA_DIR / "service-worker.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


app.mount(
    "/app",
    StaticFiles(directory=PWA_DIR),
    name="app",
)


class QueryRequest(BaseModel):
    text: str
    session_id: str | None = Field(
        default=None,
        max_length=128,
    )


    request_id: str | None = Field(default=None, min_length=1, max_length=128)


class QueryCancelRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    request_id: str = Field(min_length=1, max_length=128)


_active_queries = {}
_active_queries_lock = threading.Lock()


class ListCreateRequest(BaseModel):
    name: str


class ListItemRequest(BaseModel):
    item: str | None = None
    items: list[str] | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_items(self):
        if (self.item is None) == (self.items is None):
            raise ValueError("Provide either item or items, not both.")
        values = [self.item] if self.item is not None else self.items
        if any(not value.strip() for value in values):
            raise ValueError("List items cannot be empty.")
        return self


class ListItemUpdateRequest(BaseModel):
    item: str = Field(min_length=1, max_length=500)


class ListItemEditRequest(ListItemUpdateRequest):
    old_item: str = Field(min_length=1)


class AlarmCreateRequest(BaseModel):
    time: str = Field(
        min_length=1,
        max_length=128,
    )
    tone: str | None = Field(
        default=None,
        max_length=255,
    )
    alarm_type: str = Field(
        default="wake_up",
        pattern=r"^(?:reminder|wake_up)$",
    )


def _make_json_safe(value):
    """
    Convert subsystem results into JSON-compatible values.

    Some deterministic engines return objects such as SymPy numbers,
    which FastAPI cannot serialize directly.
    """

    if value is None or isinstance(
        value,
        (
            str,
            int,
            float,
            bool,
        ),
    ):
        return value

    if isinstance(value, dict):
        return {
            str(key): _make_json_safe(item)
            for key, item in value.items()
        }

    if isinstance(
        value,
        (
            list,
            tuple,
            set,
        ),
    ):
        return [
            _make_json_safe(item)
            for item in value
        ]

    return str(value)


def run_saturn_query(
    text: str,
    session_id=None,
):
    text = text.strip()

    if not text:
        raise HTTPException(
            status_code=400,
            detail="Query text cannot be empty.",
        )

    try:
        result = saturn.handle_query(
            text,
            session_id=session_id,
        )

        return _make_json_safe(result)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"S.A.T.U.R.N. query failed: {exc}",
        ) from exc


@app.get("/")
def root():
    return FileResponse(
        PWA_DIR / "index.html"
    )


@app.get("/api/health")
def health():
    return {
        "success": True,
        "status": "online",
    }


@app.post("/api/query")
def query_saturn(request: QueryRequest):
    if request.request_id is None:
        result = run_saturn_query(request.text, session_id=request.session_id)
    else:
        if not request.session_id or not request.session_id.strip():
            raise HTTPException(400, "Cancellable requests require a session ID.")
        key = (request.session_id, request.request_id)
        token = CancellationToken()
        with _active_queries_lock:
            if key in _active_queries:
                raise HTTPException(409, "Request is already active.")
            if len(_active_queries) >= 128:
                raise HTTPException(503, "Too many active requests.")
            _active_queries[key] = token
        try:
            with cancellation_scope(token):
                result = run_saturn_query(request.text, session_id=request.session_id)
        finally:
            with _active_queries_lock:
                _active_queries.pop(key, None)

    display_text = result.get("response", "")

    return {
        "success": True,
        "query": request.text.strip(),
        "result": result,
        "display_text": display_text,
        "speech_text": spoken_response(result),
    }


@app.post("/api/query/cancel")
def cancel_query(request: QueryCancelRequest):
    with _active_queries_lock:
        token = _active_queries.get((request.session_id, request.request_id))
    if token is not None:
        token.cancel()
    return {"success": True, "found": token is not None}


# ============================================================
# LISTS API
# ============================================================


@app.get("/api/lists")
def get_lists():
    result = get_all_lists()

    return {
        "success": result.get(
            "success",
            False,
        ),
        "result": result,
    }


def _run_list_operation(action, list_name, items=()):
    """Use explicit parameters instead of interpolating chat commands."""
    try:
        data = apply_list_operation(action, list_name, items)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"S.A.T.U.R.N. list operation failed: {exc}",
        ) from exc

    # Preserve the API response shape expected by the existing PWA.
    result = {
        "success": data["success"],
        "domain": "lists",
        "response": data["response"],
        "data": data,
    }
    if "speech_text" in data:
        result["speech_text"] = data["speech_text"]
    return {"success": data["success"], "result": result}


@app.post("/api/lists")
def create_list(request: ListCreateRequest):
    return _run_list_operation("create", request.name)


@app.get("/api/lists/{list_name}")
def get_list(list_name: str):
    return _run_list_operation("show", list_name)


@app.post("/api/lists/{list_name}/items")
def add_list_item(
    list_name: str,
    request: ListItemRequest,
):
    items = [request.item] if request.item is not None else request.items
    return _run_list_operation("add", list_name, items)


@app.patch("/api/lists/{list_name}/items")
def edit_list_item_by_value(list_name: str, request: ListItemEditRequest):
    result = update_list_item(list_name, request.old_item, request.item)
    return {"success": result["success"], "result": result}


@app.patch("/api/lists/{list_name}/items/{item:path}")
def edit_list_item(
    list_name: str,
    item: str,
    request: ListItemUpdateRequest,
):
    result = update_list_item(
        list_name,
        item,
        request.item,
    )
    return {
        "success": result["success"],
        "result": result,
    }


class ListItemRemoveRequest(BaseModel):
    item: str = Field(min_length=1)


@app.post("/api/lists/{list_name}/items/remove")
def remove_list_item_by_value(list_name: str, request: ListItemRemoveRequest):
    return _run_list_operation("remove", list_name, [request.item])


@app.delete("/api/lists/{list_name}/items/{item:path}")
def remove_list_item(
    list_name: str,
    item: str,
):
    return _run_list_operation("remove", list_name, [item])


@app.delete("/api/lists/{list_name}/items")
def clear_list(list_name: str):
    return _run_list_operation("clear", list_name)


@app.delete("/api/lists/{list_name}")
def delete_list(list_name: str):
    return _run_list_operation("delete", list_name)


# ============================================================
# ALARMS API
# ============================================================


@app.get("/api/alarm-tones")
def get_alarm_tones():
    tones = list_alarm_tones()

    return {
        "success": True,
        "default_tone": DEFAULT_ALARM_TONE_NAME,
        "tones": [
            {
                "name": tone["name"],
                "filename": tone["filename"],
            }
            for tone in tones
        ],
    }


@app.get("/api/alarm-tones/{tone_name}")
def preview_alarm_tone(tone_name: str):
    tone = resolve_alarm_tone(
        tone_name
    )

    if tone is None:
        raise HTTPException(
            status_code=404,
            detail="Alarm tone not found.",
        )

    return FileResponse(
        tone["path"],
        media_type="audio/wav",
        filename=tone["filename"],
        headers={
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/alarms")
def get_alarms():
    result = run_saturn_query(
        "show my alarms"
    )

    return {
        "success": result.get(
            "success",
            False,
        ),
        "result": result,
    }


@app.post("/api/alarms")
def create_alarm(request: AlarmCreateRequest):
    clean_time = request.time.strip()

    if request.alarm_type == "reminder":
        query_parts = [
            f"remind me at {clean_time}"
        ]
    else:
        query_parts = [
            f"set an alarm for {clean_time}"
        ]

    if request.tone:
        query_parts.append(
            f"with the {request.tone.strip()} tone"
        )

    if request.alarm_type == "reminder":
        query_parts.append(
            "for 10 seconds"
        )
    else:
        query_parts.append(
            "until dismissed"
        )

    result = run_saturn_query(
        " ".join(
            query_parts
        )
    )

    return {
        "success": result.get(
            "success",
            False,
        ),
        "result": result,
    }


@app.post("/api/alarms/stop")
def stop_ringing_alarm():
    result = run_saturn_query(
        "stop the alarm"
    )

    return {
        "success": result.get(
            "success",
            False,
        ),
        "result": result,
    }


@app.post("/api/alarms/snooze")
def snooze_ringing_alarm():
    result = run_saturn_query(
        "snooze the alarm for 10 minutes"
    )

    return {
        "success": result.get(
            "success",
            False,
        ),
        "result": result,
    }


@app.delete("/api/alarms")
def cancel_all_alarms():
    result = run_saturn_query(
        "cancel all my alarms"
    )

    return {
        "success": result.get(
            "success",
            False,
        ),
        "result": result,
    }


@app.delete("/api/alarms/{alarm_time}")
def cancel_alarm(alarm_time: str):
    result = run_saturn_query(
        f"cancel my {alarm_time} alarm"
    )

    return {
        "success": result.get(
            "success",
            False,
        ),
        "result": result,
    }
