import time

from assistant_tools.alarm_playback import (
    is_dismissal_required_alarm_ringing,
)
from core.saturn_instance import get_saturn
from voice.alarm_control import (
    ALARM_CONTROL_PHRASE_LIMIT_SECONDS,
    ALARM_CONTROL_TIMEOUT_SECONDS,
    is_wake_free_alarm_command,
)
from voice.conversation_control import (
    is_silent_follow_up_timeout,
    load_voice_timing,
    load_follow_up_limit,
    should_listen_for_follow_up,
)
from voice.response_control import run_query_with_interrupt, speak_with_interrupt
from voice.speech_format import spoken_response
from voice.speech_to_text import listen_once
from voice.text_to_speech import speak_and_wait


ACKNOWLEDGEMENT = "Yes?"
VOICE_SESSION_ID = "voice"


def _end_exchange(saturn):
    saturn.list_clarifications.clear(VOICE_SESSION_ID)
    saturn.reboot_controller.cancel(VOICE_SESSION_ID)


def _listen_for_turn(timing, prefix, listen):
    return listen(
        timeout=timing[f"{prefix}_timeout"],
        phrase_time_limit=timing[f"{prefix}_phrase_limit"],
        **{key: timing[key] for key in (
            "pause_threshold", "phrase_threshold",
            "non_speaking_duration", "ambient_duration",
        )},
    )


def run_conversation(saturn, timing, max_follow_ups, *,
                     listen=listen_once, speak=speak_and_wait,
                     run_query=run_query_with_interrupt,
                     speak_reply=speak_with_interrupt, output=print):
    """Run one bounded, wake-free exchange; release state on every exit."""
    try:
        for turn in range(max_follow_ups + 1):
            prefix = "command" if turn == 0 else "follow_up"
            output("Listening for command..." if turn == 0
                   else "Listening for follow-up...")
            heard = _listen_for_turn(timing, prefix, listen)
            if not heard.get("success"):
                if turn and is_silent_follow_up_timeout(heard):
                    output("Follow-up window closed.")
                    break
                response = heard.get("response", "I couldn't hear you.")
                output(f"S.A.T.U.R.N.: {response}")
                if heard.get("error"):
                    output(f"STT error: {heard['error']}")
                speak(response)
                break
            command = heard["text"]
            output(f"You: {command}")
            result, stopped = run_query(
                lambda: saturn.handle_query(command, session_id=VOICE_SESSION_ID),
                listen=listen,
            )
            if stopped or (result.get("data") or {}).get("action") == "request_cancelled":
                output("Request stopped.")
                break
            output(f"S.A.T.U.R.N.: {result.get('response', '')}")
            if speak_reply(spoken_response(result), listen=listen, speak=speak):
                output("Spoken reply stopped.")
                break
            if not should_listen_for_follow_up(result):
                break
        else:
            output("Follow-up turn limit reached; waiting for wake word.")
    except Exception as error:
        output(f"Voice exchange failed: {error}")
    finally:
        _end_exchange(saturn)


def wait_with_audio_recovery(wait, model, *, interrupt_check, sleep=time.sleep):
    """Retry a disconnected microphone without exiting the voice service."""
    delay = 1
    while True:
        try:
            return wait(model, interrupt_check=interrupt_check)
        except OSError as error:
            print(f"SATURN microphone unavailable: {error}; retrying in {delay}s.")
            model.reset()
            sleep(delay)
            delay = min(delay * 2, 10)


def main():
    from voice.wake_word import MODEL_PATH, create_wake_model, wait_for_wake_word

    print("Starting S.A.T.U.R.N. voice assistant...")

    # ----------------------------------------------------------
    # Initialize SATURN
    # ----------------------------------------------------------
    saturn = get_saturn()
    voice_timing = load_voice_timing()
    max_follow_ups = load_follow_up_limit()

    # ----------------------------------------------------------
    # Load custom Hey Saturn wake-word model
    # ----------------------------------------------------------
    print(
        f"Loading wake-word model: {MODEL_PATH}"
    )

    wake_model = create_wake_model()

    print(
        "S.A.T.U.R.N. voice assistant is ready."
    )

    print(
        "Press Ctrl+C to stop.\n"
    )

    try:
        while True:

            # --------------------------------------------------
            # 1. Wait for "Hey Saturn"
            # --------------------------------------------------
            wake_event = wait_with_audio_recovery(
                wait_for_wake_word, wake_model,
                interrupt_check=(
                    is_dismissal_required_alarm_ringing
                ),
            )

            if wake_event is None:
                print(
                    "Continuous alarm active; "
                    "listening for stop or snooze..."
                )

                speech_result = listen_once(
                    timeout=(
                        ALARM_CONTROL_TIMEOUT_SECONDS
                    ),
                    phrase_time_limit=(
                        ALARM_CONTROL_PHRASE_LIMIT_SECONDS
                    ),
                )

                if not speech_result["success"]:
                    # A missing device or recognition-service failure can
                    # return immediately; avoid spinning while the alarm rings.
                    if not is_silent_follow_up_timeout(speech_result):
                        time.sleep(1)
                    continue

                command = speech_result["text"]

                if not is_wake_free_alarm_command(
                    command
                ):
                    print(
                        "Ignored non-alarm speech "
                        "while alarm was ringing."
                    )
                    continue

                print(
                    f"You: {command}"
                )

                result = saturn.handle_query(
                    command,
                    session_id=VOICE_SESSION_ID,
                )

                response = result.get(
                    "response",
                    "I couldn't control the alarm.",
                )

                print(
                    f"S.A.T.U.R.N.: {response}"
                )

                speak_and_wait(spoken_response(result))

                print()
                continue

            # --------------------------------------------------
            # 2. Acknowledge wake event
            #
            # Wait for the actual TTS engine to finish instead
            # of guessing how long "Yes?" takes.
            # --------------------------------------------------
            print(
                "S.A.T.U.R.N.: Yes?"
            )

            speak_and_wait(
                ACKNOWLEDGEMENT
            )

            run_conversation(saturn, voice_timing, max_follow_ups)

    except KeyboardInterrupt:
        print(
            "\nStopping S.A.T.U.R.N. "
            "voice assistant..."
        )


if __name__ == "__main__":
    main()
