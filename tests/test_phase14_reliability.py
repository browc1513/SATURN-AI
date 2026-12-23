"""Phase 1.4: silent reliability tests, including real process contention."""
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import multiprocessing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import wave

import pytest
from fastapi.testclient import TestClient

from ai_models.personal_memory import PersonalMemoryStore
from assistant_tools import alarm_playback, alarm_tool, alarm_tones, eisenhower_tool, list_tool
from assistant_tools.reboot_control import RebootController
from assistant_tools.storage_tool import atomic_save_json, storage_transaction
from core.saturn_personality import SATURN
from voice import audio_devices
from voice.conversation_control import load_voice_timing
from voice.voice_assistant import run_conversation, wait_with_audio_recovery


@pytest.fixture
def shared_files(tmp_path, monkeypatch):
    monkeypatch.setattr(alarm_tool, "ALARMS_FILE", str(tmp_path / "alarms.json"))
    monkeypatch.setattr(alarm_playback, "ALARM_PLAYBACK_STATE_FILE", str(tmp_path / "playback.json"))
    monkeypatch.setattr(list_tool, "LISTS_FILE", str(tmp_path / "lists.json"))
    monkeypatch.setattr(eisenhower_tool, "MATRICES_FILE", tmp_path / "matrices.json")
    monkeypatch.setenv("SATURN_MEMORY_DATABASE", str(tmp_path / "memory.db"))
    monkeypatch.setenv("SATURN_ALARM_TONES_DIR", str(tmp_path / "tones"))
    monkeypatch.delenv("SATURN_AUDIO_OUTPUT_DEVICE", raising=False)
    monkeypatch.delenv("SATURN_MICROPHONE_NAME", raising=False)
    return tmp_path


def test_stale_worker_cannot_clear_new_alarm(shared_files):
    old = alarm_playback.begin_alarm_playback("old", True)
    assert alarm_playback.stop_alarm_playback()
    assert not alarm_playback.is_alarm_ringing()
    new = alarm_playback.begin_alarm_playback("new", True)
    alarm_playback.finish_alarm_playback("old", True, old)
    assert new != old
    assert alarm_playback.get_ringing_alarm_ids() == ["new"]
    assert alarm_playback.is_dismissal_required_alarm_ringing()
    assert not alarm_playback.refresh_alarm_playback(old, "old")
    alarm_playback.finish_alarm_playback("new", True, new)
    assert not alarm_playback.is_alarm_ringing()


def test_expired_worker_cannot_resurrect_after_restart(shared_files):
    old = alarm_playback.begin_alarm_playback("old", True)
    path = shared_files / "playback.json"
    state = json.loads(path.read_text())
    state["updated_at"] = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    atomic_save_json(path, state)
    new = alarm_playback.begin_alarm_playback("new", True)
    assert new != old
    assert not alarm_playback.refresh_alarm_playback(old, "old")
    alarm_playback.finish_alarm_playback("old", True, old)
    assert alarm_playback.get_ringing_alarm_ids() == ["new"]


def test_heartbeat_checks_stop_without_continuous_disk_writes(shared_files, monkeypatch):
    token = alarm_playback.begin_alarm_playback("running", True)
    save = Mock(wraps=alarm_playback._save_state)
    monkeypatch.setattr(alarm_playback, "_save_state", save)
    for _ in range(10):
        assert alarm_playback.refresh_alarm_playback(token, "running")
    save.assert_not_called()
    alarm_playback.stop_alarm_playback()
    assert not alarm_playback.refresh_alarm_playback(token, "running")


def ringing_alarm():
    alarm = alarm_tool.handle_alarm_query("Set an alarm for 7 AM")["alarm"]
    generation = alarm_playback.begin_alarm_playback(alarm["id"], True)
    return alarm, generation


def test_snooze_write_failure_keeps_original_alarm_ringing(shared_files, monkeypatch):
    alarm, generation = ringing_alarm()
    original = (shared_files / "alarms.json").read_bytes()
    monkeypatch.setattr(alarm_tool, "_save_alarms", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        alarm_tool.handle_alarm_query("snooze for five minutes")
    assert alarm_playback.refresh_alarm_playback(generation, alarm["id"])
    assert (shared_files / "alarms.json").read_bytes() == original


def test_snooze_rejects_changed_ringing_alarm(shared_files, monkeypatch):
    alarm, _ = ringing_alarm()
    def different_alarm():
        alarm_playback.stop_alarm_playback()
        alarm_playback.begin_alarm_playback("other", True)
        return [alarm["id"]]
    monkeypatch.setattr(alarm_tool, "get_ringing_alarm_ids", different_alarm)
    result = alarm_tool.handle_alarm_query("snooze for 5 minutes")
    assert not result["success"]
    assert alarm_playback.get_ringing_alarm_ids() == ["other"]
    assert len(alarm_tool._load_alarms()) == 1


@pytest.mark.parametrize("command", ["snooze for a while", "snooze for zero minutes", "snooze for 121 minutes"])
def test_invalid_snooze_does_not_silence_alarm(shared_files, command):
    alarm, generation = ringing_alarm()
    assert not alarm_tool.handle_alarm_query(command)["success"]
    assert alarm_playback.refresh_alarm_playback(generation, alarm["id"])


@pytest.mark.parametrize("bad", [b"{bad", b"{}", b'["bad record"]', b"\xff"])
def test_corrupt_alarm_store_never_overwritten_and_stop_still_works(shared_files, bad):
    path = shared_files / "alarms.json"
    path.write_bytes(bad)
    alarm_playback.begin_alarm_playback("old", True)
    with pytest.raises(ValueError):
        alarm_tool.handle_alarm_query("set an alarm for 8 AM")
    assert path.read_bytes() == bad
    assert alarm_tool.handle_alarm_query("turn off the alarm")["stopped"]
    assert path.read_bytes() == bad


def test_user_cannot_cancel_wrong_or_ambiguous_clock_alarm(shared_files):
    one = alarm_tool.handle_alarm_query("set an alarm for 7 AM")
    assert one["success"]
    assert not alarm_tool.handle_alarm_query("cancel my 8 AM alarm")["success"]
    alarm_tool.handle_alarm_query("set an alarm for 7 AM")
    assert not alarm_tool.handle_alarm_query("cancel my 7 AM alarm")["success"]
    assert len(alarm_tool.handle_alarm_query("show my alarms")["alarms"]) == 2


def test_set_until_snooze_is_not_a_snooze_request(shared_files):
    result = alarm_tool.handle_alarm_query("set an alarm for 8 AM until I snooze")
    assert result["success"] and result["action"] == "set"


@pytest.mark.parametrize("bad", [b"{}", b'[{}]', b"broken"])
def test_matrix_storage_fails_closed(shared_files, bad):
    path = shared_files / "matrices.json"
    path.write_bytes(bad)
    with pytest.raises(eisenhower_tool.MatrixStorageError):
        eisenhower_tool.create_matrix("Do not overwrite")
    assert path.read_bytes() == bad


def test_atomic_json_keeps_previous_file_when_serialization_fails(shared_files):
    path = shared_files / "atomic.json"
    with storage_transaction(path):
        atomic_save_json(path, {"original": True})
        with pytest.raises(TypeError):
            atomic_save_json(path, {"invalid": object()})
    assert json.loads(path.read_text()) == {"original": True}
    assert not list(shared_files.glob("atomic.json.*.tmp"))


def _process_work(args):
    """Independent spawned interpreters act like API/voice services."""
    path, matrix_id, worker = args
    root = Path(path)
    list_tool.LISTS_FILE = str(root / "lists.json")
    alarm_tool.ALARMS_FILE = str(root / "alarms.json")
    eisenhower_tool.MATRICES_FILE = root / "matrices.json"
    memory = PersonalMemoryStore(root / "memory.db")
    statuses = []
    for number in range(8):
        text = f"process {worker} item {number}"
        assert list_tool.apply_list_operation("add", "reliability", [text])["success"]
        assert alarm_tool.handle_alarm_query("set an alarm for 7 AM")["success"]
        eisenhower_tool.add_task(matrix_id, text, "Q1")
        assert memory.remember(text)["status"] == "created"
        statuses.append(memory.remember("shared memory")["status"])
    return statuses


def _claim_due(path):
    alarm_tool.ALARMS_FILE = path
    return [alarm["id"] for alarm in alarm_tool.check_due_alarms()]


def test_real_cross_process_persistence_and_duplicate_claims(shared_files):
    list_tool.apply_list_operation("create", "reliability")
    matrix = eisenhower_tool.create_matrix("Reliability")
    memory = PersonalMemoryStore(shared_files / "memory.db")
    # Four processes independently modify each store under contention.
    with ProcessPoolExecutor(max_workers=4, mp_context=multiprocessing.get_context("spawn")) as pool:
        results = list(pool.map(_process_work, [(str(shared_files), matrix["id"], worker) for worker in range(4)]))
        assert sum(value == "created" for result in results for value in result) == 1
        assert len(list_tool.get_all_lists()["lists"][0]["items"]) == 32
        assert len(eisenhower_tool.get_matrices()[0]["tasks"]) == 32
        assert len(PersonalMemoryStore(shared_files / "memory.db").list_memories()) == 33
        assert len(memory.list_memories()) == 33
        with storage_transaction(alarm_tool.ALARMS_FILE):
            alarms = alarm_tool._load_alarms()
            assert len(alarms) == len({alarm["id"] for alarm in alarms}) == 32
            for alarm in alarms:
                alarm["trigger_at"] = (alarm_tool._now() - timedelta(minutes=1)).isoformat()
            alarm_tool._save_alarms(alarms)
        claimed = list(pool.map(_claim_due, [alarm_tool.ALARMS_FILE] * 4))
        ids = [alarm_id for group in claimed for alarm_id in group]
        assert len(ids) == len(set(ids)) == 32


def test_persistent_memory_shared_by_two_saturn_instances(shared_files):
    voice = SATURN(start_alarm_monitor=False)
    api = SATURN(start_alarm_monitor=False)
    result = voice.handle_query("Remember that my research topic is plasma physics", session_id="voice")
    assert result["success"]
    result = api.handle_query("What do you remember about me?", session_id="phone")
    assert result["success"] and "plasma physics" in result["response"]
    assert SATURN(start_alarm_monitor=False).personal_memory.search("plasma physics")


def test_voice_reboot_confirmation_through_real_conversation_flow(shared_files):
    saturn = SATURN(start_alarm_monitor=False)
    saturn.reboot_controller = RebootController(enabled=True, executor=Mock())
    schedule = Mock()
    saturn.reboot_controller.schedule_reboot = schedule
    messages = iter(["reboot Saturn", "confirm reboot"])
    def listen(**kwargs):
        return {"success": True, "text": next(messages)}
    run_conversation(saturn, load_voice_timing({}), 3, listen=listen,
                     run_query=lambda query, **kwargs: (query(), False),
                     speak_reply=lambda *args, **kwargs: False, output=lambda _: None)
    schedule.assert_called_once_with()
    assert not saturn.reboot_controller.has_pending_confirmation("voice")


def test_unrelated_turn_invalidates_reboot_confirmation(shared_files):
    saturn = SATURN(start_alarm_monitor=False)
    saturn.reboot_controller = RebootController(enabled=True, executor=Mock())
    schedule = Mock()
    saturn.reboot_controller.schedule_reboot = schedule
    saturn.handle_query("reboot Saturn", session_id="voice")
    saturn.handle_query("show my alarms", session_id="voice")
    assert not saturn.handle_query("confirm reboot", session_id="voice")["success"]
    schedule.assert_not_called()


def test_reboot_confirmation_expiry_reports_expired(shared_files):
    clock = [0.0]
    saturn = SATURN(start_alarm_monitor=False)
    saturn.reboot_controller = RebootController(enabled=True, executor=Mock(), clock=lambda: clock[0])
    saturn.handle_query("reboot Saturn", session_id="voice")
    clock[0] = 31.0
    result = saturn.handle_query("confirm reboot", session_id="voice")
    assert result["data"]["action"] == "reboot_expired"


class FakeAudio:
    def __init__(self, devices):
        self.devices = devices
    def get_device_count(self):
        return len(self.devices)
    def get_device_info_by_index(self, index):
        return self.devices[index]


def test_jabra_selection_reenumerates_and_rejects_ambiguity(shared_files, monkeypatch):
    monkeypatch.setenv("SATURN_MICROPHONE_NAME", "Jabra")
    jabra = {"name": "Jabra Speak", "maxInputChannels": 1}
    output = {"name": "Jabra speaker only", "maxInputChannels": 0}
    other = {"name": "Other mic", "maxInputChannels": 1}
    assert audio_devices.resolve_input_device(FakeAudio([other, jabra, output])) == 1
    assert audio_devices.resolve_input_device(FakeAudio([jabra, other, output])) == 0
    with pytest.raises(OSError):
        audio_devices.resolve_input_device(FakeAudio([other, output]))
    with pytest.raises(OSError):
        audio_devices.resolve_input_device(FakeAudio([jabra, jabra]))


def test_wake_listener_recovers_after_disconnection():
    model = Mock()
    wait = Mock(side_effect=[OSError("unplugged"), OSError("still unplugged"), {"score": 1}])
    sleep = Mock()
    result = wait_with_audio_recovery(wait, model, interrupt_check=lambda: False, sleep=sleep)
    assert result == {"score": 1}
    assert [call.args[0] for call in sleep.call_args_list] == [1, 2]
    assert model.reset.call_count == 2


def write_wav(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(b"\x00\x00" * 800)


def test_custom_alarm_preview_uses_real_valid_wav_and_fallback(shared_files, monkeypatch):
    from api.saturn_api import app
    custom = shared_files / "tones" / "Custom.wav"
    default = shared_files / "tones" / "Saturn Alarm 1.wav"
    write_wav(custom)
    write_wav(default)
    with TestClient(app) as client:
        assert client.get("/api/alarm-tones/Custom").content == custom.read_bytes()
        assert client.get("/api/alarm-tones/unknown").status_code == 404
    monkeypatch.setattr(alarm_tones, "DEFAULT_ALARM_TONE_NAME", "Saturn Alarm 1")
    monkeypatch.setenv("SATURN_AUDIO_OUTPUT_DEVICE", "plughw:CARD=Jabra")
    monkeypatch.setattr(alarm_tool.sys, "platform", "linux")
    calls = []
    def player(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(poll=lambda: 1 if len(calls) == 1 else 0)
    monkeypatch.setattr(alarm_tool.subprocess, "Popen", player)
    assert alarm_tool.play_alarm_sound(repetitions=1, alarm_id="a", tone="Custom.wav")
    assert [Path(command[-1]).name for command in calls] == ["Custom.wav", "Saturn Alarm 1.wav"]
    assert all(command[2:4] == ["-D", "plughw:CARD=Jabra"] for command in calls)
    assert not alarm_playback.is_alarm_ringing()


def test_api_stop_and_snooze_share_live_playback_state(shared_files):
    from api.saturn_api import app
    source, generation = ringing_alarm()
    with TestClient(app) as client:
        snoozed = client.post("/api/alarms/snooze").json()
        assert snoozed["success"]
        assert not alarm_playback.refresh_alarm_playback(generation, source["id"])
        assert snoozed["result"]["data"]["alarm"]["snoozed_from_alarm_id"] == source["id"]
        second = alarm_playback.begin_alarm_playback("new", True)
        assert client.post("/api/alarms/stop").json()["result"]["data"]["stopped"]
        assert not alarm_playback.refresh_alarm_playback(second, "new")


def test_tts_output_timeout_releases_player_and_uses_selected_device(shared_files, monkeypatch):
    from voice import text_to_speech as tts

    class Voice:
        def synthesize_wav(self, text, wav):
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(b"\x00\x00" * 800)

    player = Mock()
    player.poll.side_effect = lambda: 0 if player.terminate.called else None
    player.wait.return_value = 0
    popen = Mock(return_value=player)
    monkeypatch.setenv("SATURN_AUDIO_OUTPUT_DEVICE", "plughw:CARD=Jabra")
    monkeypatch.setattr(tts.subprocess, "Popen", popen)
    clock = iter([0.0, 100.0])
    monkeypatch.setattr(tts.time, "monotonic", lambda: next(clock))
    with pytest.raises(TimeoutError):
        tts._synthesize_and_play(Voice(), "Hello")
    assert popen.call_args.args[0][:4] == ["aplay", "-q", "-D", "plughw:CARD=Jabra"]
    player.terminate.assert_called_once()
    player.wait.assert_called_once_with(timeout=1)


def test_stt_opens_selected_input_and_releases_enumeration(shared_files, monkeypatch):
    monkeypatch.setenv("SATURN_MICROPHONE_NAME", "Jabra")
    audio = FakeAudio([{"name": "Jabra Speak", "maxInputChannels": 1}])
    audio.terminate = Mock()
    microphone = Mock(return_value="selected")
    microphone.get_pyaudio.return_value = SimpleNamespace(PyAudio=lambda: audio)
    assert audio_devices.speech_recognition_microphone(SimpleNamespace(Microphone=microphone)) == "selected"
    microphone.assert_called_once_with(device_index=0)
    audio.terminate.assert_called_once()


def test_reboot_scheduler_suppresses_duplicate_pending_timers(shared_files, monkeypatch):
    executor = Mock()
    controller = RebootController(enabled=True, executor=executor)
    timer = Mock()
    timer.is_alive.return_value = True
    timer_factory = Mock(return_value=timer)
    monkeypatch.setattr("assistant_tools.reboot_control.threading.Timer", timer_factory)
    assert controller.schedule_reboot() is controller.schedule_reboot()
    timer_factory.assert_called_once()
    timer.start.assert_called_once()
    executor.assert_not_called()
