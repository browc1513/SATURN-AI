"""Phase 1.3 behavioral tests without a physical microphone or Ollama."""
import http.client
import json
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from ai_models.ollama_client import OllamaClient
from api import saturn_api
from assistant_tools import list_tool
from core.cancellation import (
    CancellationToken, QueryCancelled, cancellation_scope, checkpoint,
    current_token, interruptible_connection, cancelled_result,
)
from core.saturn_personality import SATURN
from voice.conversation_control import load_voice_timing, load_follow_up_limit
from voice.response_control import run_query_with_interrupt
from voice.speech_format import spoken_response, to_speech_text


def test_speech_formatting_keeps_display_unchanged():
    display = "# **Results** 🎉\n- [x] Done\nSee [source](https://example.com)."
    result = {"response": display}
    speech = spoken_response(result)
    assert speech == "Results. Done. See source."
    assert result["response"] == display
    assert spoken_response({"response": display, "speech_text": ""}) == ""


def test_math_and_url_speech():
    speech = to_speech_text(r"$\frac{1}{2} + \sqrt{x^2}$")
    assert "numerator 1 and denominator 2" in speech
    assert "square root of" in speech
    assert "power of 2" in speech
    assert to_speech_text("Visit www.example.com for more.") == "Visit for more."


@pytest.mark.parametrize("value", ["nan", "inf", "-1", "0"])
def test_invalid_listening_duration(value):
    with pytest.raises(ValueError):
        load_voice_timing({"SATURN_VOICE_COMMAND_TIMEOUT": value})


def test_invalid_timing_relationship_and_follow_up_limit():
    with pytest.raises(ValueError):
        load_voice_timing({"SATURN_VOICE_PAUSE_THRESHOLD": "0.2"})
    with pytest.raises(ValueError):
        load_follow_up_limit({"SATURN_VOICE_MAX_FOLLOW_UP_TURNS": "0"})
    assert load_follow_up_limit({}) == 8


def test_clarification_only_mutates_existing_list_in_same_session(tmp_path, monkeypatch):
    monkeypatch.setattr(list_tool, "LISTS_FILE", str(tmp_path / "lists.json"))
    saturn = SATURN(start_alarm_monitor=False)
    saturn.handle_query("create a grocery list", session_id="a")
    saturn.handle_query("create a research list", session_id="a")
    prompt = saturn.handle_query("add milk to my list", session_id="a")
    assert prompt["data"]["action"] == "clarify_list"
    assert "grocery" in prompt["response"].lower()
    assert saturn.list_clarifications.resolve("grocery", "b") is None
    result = saturn.handle_query("grocery", session_id="a")
    assert result["data"]["added"] == ["milk"]
    assert saturn.list_clarifications.resolve("research", "a") is None
    assert not saturn.handle_query("add eggs to my grocry list", session_id="a")["success"]
    assert {x["name"] for x in list_tool.get_all_lists()["lists"]} == {"grocery", "research"}


def test_clarification_expires_and_cancel_clears(tmp_path, monkeypatch):
    monkeypatch.setattr(list_tool, "LISTS_FILE", str(tmp_path / "lists.json"))
    saturn = SATURN(start_alarm_monitor=False)
    saturn.handle_query("create a grocery list", session_id="a")
    clock = [0]
    saturn.list_clarifications.clock = lambda: clock[0]
    saturn.handle_query("add milk to my list", session_id="a")
    clock[0] = 31
    assert saturn.list_clarifications.resolve("grocery", "a") is None
    saturn.handle_query("add milk to my list", session_id="a")
    saturn.handle_query("stop generating", session_id="a")
    assert saturn.list_clarifications.resolve("grocery", "a") is None
    assert list_tool.get_all_lists()["lists"][0]["items"] == []


def test_stop_interrupts_active_query():
    started = threading.Event()
    def listen(**kwargs):
        assert started.wait(2)
        return {"success": True, "text": "Stop searching"}
    def query():
        started.set()
        assert current_token().event.wait(2)
        with pytest.raises(QueryCancelled):
            checkpoint()
        return cancelled_result()
    result, stopped = run_query_with_interrupt(query, listen=listen)
    assert stopped and result["data"]["action"] == "request_cancelled"
    assert current_token() is None


@pytest.mark.parametrize("kind", ["ollama", "web"])
def test_stop_releases_blocked_http_read(kind):
    writing = threading.Event()
    release = threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert payload["stream"] is True
            self.do_GET()
        def do_GET(self):
            self.send_response(200)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b'{"message":{"content":"partial"},"done":false}\n')
            self.wfile.flush()
            writing.set()
            release.wait(5)
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    serve = threading.Thread(target=server.serve_forever, daemon=True)
    serve.start()
    token = CancellationToken()
    def call():
        with cancellation_scope(token):
            if kind == "ollama":
                OllamaClient(model="test", base_url=f"http://127.0.0.1:{server.server_port}", timeout=10).chat("Hi")
            else:
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                try:
                    with interruptible_connection(conn):
                        conn.request("GET", "/")
                        with conn.getresponse() as response:
                            response.read()
                finally:
                    conn.close()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(call)
            try:
                assert writing.wait(2)
                token.cancel()
                with pytest.raises(QueryCancelled):
                    future.result(timeout=2)
            finally:
                release.set()
    finally:
        server.shutdown()
        server.server_close()


def test_cancel_api_isolated_by_session_and_request(monkeypatch):
    ready = threading.Event()
    def query(text, session_id):
        ready.set()
        assert current_token().event.wait(3)
        return cancelled_result()
    monkeypatch.setattr(saturn_api, "run_saturn_query", query)
    with TestClient(saturn_api.app) as client, ThreadPoolExecutor() as pool:
        request = {"session_id": "a", "request_id": "x"}
        future = pool.submit(client.post, "/api/query", json={**request, "text": "Slow"})
        assert ready.wait(2)
        assert not client.post("/api/query/cancel", json={**request, "session_id": "b"}).json()["found"]
        assert not client.post("/api/query/cancel", json={**request, "request_id": "y"}).json()["found"]
        assert client.post("/api/query/cancel", json=request).json()["found"]
        assert future.result(timeout=3).json()["result"]["data"]["action"] == "request_cancelled"
        assert not client.post("/api/query/cancel", json=request).json()["found"]


def test_tts_model_load_failure_releases_waiting_jobs(monkeypatch):
    from voice import text_to_speech as tts
    jobs = queue.Queue()
    finished = threading.Event()
    monkeypatch.setattr(tts, "_speech_queue", jobs)
    monkeypatch.setattr(tts, "_voice_enabled", True)
    monkeypatch.setattr(tts, "_load_voice", Mock(side_effect=RuntimeError("missing model")))
    jobs.put({"text": "test", "finished_event": finished})
    jobs.put(None)
    worker = threading.Thread(target=tts._speech_worker, daemon=True)
    worker.start()
    assert finished.wait(2)
    worker.join(2)
    assert not worker.is_alive()


def test_contextual_follow_up_stays_in_session(monkeypatch):
    saturn = SATURN(start_alarm_monitor=False)
    saturn.personal_memory = None
    saturn.local_model = Mock(model="test")
    saturn.local_model.chat.return_value = "It is a confinement configuration."
    saturn.conversation_memory.add_exchange("a", "What is an FRC?", "A plasma configuration.")
    web = Mock(return_value=None)
    monkeypatch.setattr("assistant_tools.web_answer.maybe_answer_with_web", web)
    result = saturn.handle_query("Tell me more about that", session_id="a")
    assert result["success"]
    web.assert_not_called()
    history = saturn.local_model.chat.call_args.kwargs["conversation_history"]
    assert history[0]["content"] == "What is an FRC?"
    saturn.handle_query("Tell me more about that", session_id="b")
    web.assert_called_once()
    assert saturn.local_model.chat.call_args.kwargs["conversation_history"] == []


def test_cancel_during_web_search_prevents_page_read_and_memory(monkeypatch):
    saturn = SATURN(start_alarm_monitor=False)
    saturn.personal_memory = None
    saturn.local_model = Mock(model="test")
    saturn.local_model.chat.return_value = "WEB"
    token = CancellationToken()
    def search(query):
        token.cancel()
        return [{"title": "Test", "url": "https://example.org/",
                 "description": "", "published": ""}]
    read = Mock()
    monkeypatch.setattr("assistant_tools.web_answer.search_web", search)
    monkeypatch.setattr("assistant_tools.web_answer.read_public_page", read)
    with cancellation_scope(token):
        result = saturn.handle_query("What is a field reversed configuration?", session_id="a")
    assert result["data"]["action"] == "request_cancelled"
    read.assert_not_called()
    assert saturn.conversation_memory.get_history("a") == []
