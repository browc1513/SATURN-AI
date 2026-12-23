"""Wake-free stop monitoring for active requests and spoken responses."""

import threading
from contextlib import contextmanager

from core.cancellation import CancellationToken, cancellation_scope
from voice.alarm_control import normalize_alarm_control

_STOP_PHRASES = {
    "stop", "stop talking", "stop speaking", "cancel", "quiet", "be quiet",
    "never mind", "nevermind", "stop listening", "stop searching",
    "cancel search", "stop generating", "cancel request", "cancel generation",
    "cancel that", "stop saturn", "please stop",
}


def is_response_stop_command(text):
    """Match only a complete stop phrase, never incidental words."""
    return normalize_alarm_control(text) in _STOP_PHRASES


@contextmanager
def monitor_stop(cancel, listen=None):
    """Keep one short-lived monitor while a query or response is active."""
    if listen is None:
        from voice.speech_to_text import listen_once
        listen = listen_once

    finished = threading.Event()

    def monitor():
        while not finished.is_set():
            try:
                heard = listen(
                    timeout=0.8,
                    phrase_time_limit=2,
                    ambient_duration=0.1,
                    recognition_timeout=2,
                    cancel_event=finished,
                )
            except Exception:
                return
            if finished.is_set():
                return
            if heard.get("success") and is_response_stop_command(heard.get("text", "")):
                cancel()
                return
            # Avoid a tight loop if an audio device is unavailable.
            finished.wait(0.1)

    listener = threading.Thread(
        target=monitor, daemon=True, name="SATURNResponseStop"
    )
    listener.start()
    try:
        yield
    finally:
        finished.set()
        # STT uses bounded capture and network timeouts, and holds a
        # microphone lock only during capture. Do not open a new listener
        # until this one has finished its current operation.
        listener.join()


def run_query_with_interrupt(query, listen=None):
    """Interrupt active model/web calls without starting another SATURN query."""
    token = CancellationToken()
    with cancellation_scope(token), monitor_stop(token.cancel, listen):
        result = query()
    return result, token.event.is_set()


def speak_with_interrupt(text, listen=None, speak=None):
    """Speak one response while accepting only exact stop commands."""
    if not str(text or "").strip():
        return False
    if speak is None:
        from voice.text_to_speech import speak_and_wait
        speak = speak_and_wait
    cancelled = threading.Event()
    with monitor_stop(cancelled.set, listen):
        speak(text, cancel_event=cancelled)
    return cancelled.is_set()
