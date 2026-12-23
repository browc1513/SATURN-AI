from unittest.mock import Mock

from voice.conversation_control import load_voice_timing
from voice.voice_assistant import run_conversation, VOICE_SESSION_ID


def exercise(turns, *, stopped=False, speech_stopped=False, max_follow_ups=8):
    assistant = Mock()
    assistant.handle_query.return_value = {
        "success": True, "domain": "conversation", "response": "# **Answer**",
    }
    listen = Mock(side_effect=turns)
    speak = Mock()
    reply = Mock(return_value=speech_stopped)
    run_conversation(
        assistant, load_voice_timing({}), max_follow_ups,
        listen=listen, speak=speak,
        run_query=lambda query, **kwargs: (query(), stopped),
        speak_reply=reply, output=Mock(),
    )
    return assistant, listen, speak, reply


def heard(text):
    return {"success": True, "text": text}


def test_voice_assistant_loads_configurable_timing():
    timeout = {"success": False, "error": "Microphone listening timed out."}
    assistant, listen, speak, reply = exercise([heard("First"), heard("Second"), timeout])
    assert [call.kwargs["timeout"] for call in listen.call_args_list] == [10, 8, 8]
    assert [call.kwargs["phrase_time_limit"] for call in listen.call_args_list] == [30, 20, 20]
    assert [call.args[0] for call in assistant.handle_query.call_args_list] == ["First", "Second"]
    assert all(call.kwargs == {"session_id": VOICE_SESSION_ID}
               for call in assistant.handle_query.call_args_list)
    assert reply.call_args.args[0] == "Answer"
    speak.assert_not_called()
    assistant.list_clarifications.clear.assert_called_once_with(VOICE_SESSION_ID)


def test_follow_up_turn_limit_returns_to_wake_word():
    assistant, listen, _, _ = exercise([heard("First"), heard("Second")], max_follow_ups=1)
    assert listen.call_count == assistant.handle_query.call_count == 2
    assistant.reboot_controller.cancel.assert_called_once_with(VOICE_SESSION_ID)


def test_stopped_generation_does_not_speak_or_follow_up():
    _, listen, speak, reply = exercise([heard("First")], stopped=True)
    assert listen.call_count == 1
    speak.assert_not_called()
    reply.assert_not_called()


def test_stopped_speech_does_not_follow_up():
    _, listen, _, reply = exercise([heard("First")], speech_stopped=True)
    assert listen.call_count == reply.call_count == 1
