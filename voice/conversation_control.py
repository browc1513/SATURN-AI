"""
Configuration and state helpers for SATURN voice conversations.

This module contains no microphone or audio dependencies, allowing the
conversation flow to be tested silently on any development computer.
"""

import os
import math


DEFAULT_COMMAND_TIMEOUT = 10.0
DEFAULT_COMMAND_PHRASE_LIMIT = 30.0
DEFAULT_FOLLOW_UP_TIMEOUT = 8.0
DEFAULT_FOLLOW_UP_PHRASE_LIMIT = 20.0
DEFAULT_PAUSE_THRESHOLD = 1.25
DEFAULT_PHRASE_THRESHOLD = 0.25
DEFAULT_NON_SPEAKING_DURATION = 0.5
DEFAULT_AMBIENT_DURATION = 0.4

FOLLOW_UP_ACTIONS = {
    "reboot_requested",
}

CONVERSATIONAL_FOLLOW_UP_DOMAINS = {
    "conversation", "web", "math", "time", "weather", "veterinary",
}


def _positive_seconds(
    environment,
    variable,
    default,
):
    raw_value = environment.get(
        variable,
        str(default),
    )

    try:
        value = float(raw_value)
    except (
        TypeError,
        ValueError,
    ) as error:
        raise ValueError(
            f"{variable} must be a positive number."
        ) from error

    if not math.isfinite(value) or value <= 0:
        raise ValueError(
            f"{variable} must be a positive number."
        )

    return value


def load_voice_timing(environment=None):
    """
    Load configurable microphone timing without opening the microphone.
    """

    if environment is None:
        environment = os.environ

    timing = {
        "command_timeout": _positive_seconds(
            environment,
            "SATURN_VOICE_COMMAND_TIMEOUT",
            DEFAULT_COMMAND_TIMEOUT,
        ),
        "command_phrase_limit": _positive_seconds(
            environment,
            "SATURN_VOICE_COMMAND_PHRASE_LIMIT",
            DEFAULT_COMMAND_PHRASE_LIMIT,
        ),
        "follow_up_timeout": _positive_seconds(
            environment,
            "SATURN_VOICE_FOLLOW_UP_TIMEOUT",
            DEFAULT_FOLLOW_UP_TIMEOUT,
        ),
        "follow_up_phrase_limit": _positive_seconds(
            environment,
            "SATURN_VOICE_FOLLOW_UP_PHRASE_LIMIT",
            DEFAULT_FOLLOW_UP_PHRASE_LIMIT,
        ),
        "pause_threshold": _positive_seconds(
            environment,
            "SATURN_VOICE_PAUSE_THRESHOLD",
            DEFAULT_PAUSE_THRESHOLD,
        ),
        "phrase_threshold": _positive_seconds(
            environment,
            "SATURN_VOICE_PHRASE_THRESHOLD",
            DEFAULT_PHRASE_THRESHOLD,
        ),
        "non_speaking_duration": _positive_seconds(
            environment,
            "SATURN_VOICE_NON_SPEAKING_DURATION",
            DEFAULT_NON_SPEAKING_DURATION,
        ),
        "ambient_duration": _positive_seconds(
            environment,
            "SATURN_VOICE_AMBIENT_DURATION",
            DEFAULT_AMBIENT_DURATION,
        ),
    }
    if timing["non_speaking_duration"] > timing["pause_threshold"]:
        raise ValueError("Non-speaking duration cannot exceed the pause threshold.")
    if timing["phrase_threshold"] > min(
        timing["command_phrase_limit"], timing["follow_up_phrase_limit"]
    ):
        raise ValueError("Phrase threshold cannot exceed phrase limits.")
    return timing


def load_follow_up_limit(environment=None):
    environment = os.environ if environment is None else environment
    raw = environment.get("SATURN_VOICE_MAX_FOLLOW_UP_TURNS", "8")
    try:
        value = int(raw)
    except (TypeError, ValueError) as error:
        raise ValueError("SATURN_VOICE_MAX_FOLLOW_UP_TURNS must be an integer 1–50.") from error
    if not 1 <= value <= 50:
        raise ValueError("SATURN_VOICE_MAX_FOLLOW_UP_TURNS must be an integer 1–50.")
    return value


def should_listen_for_follow_up(result):
    """
    Return True while SATURN should keep the conversation open.

    Explicit workflows such as reboot confirmation can request a
    follow-up through their action or follow_up_required flag.
    Successful conversational-model responses also open a short
    hands-free follow-up window.
    """

    if not isinstance(result, dict):
        return False

    data = result.get("data")
    if isinstance(data, dict):
        if data.get("follow_up_required") is True:
            return bool(result.get("success") or data.get("action") == "clarify_list")

    if not result.get("success"):
        return False

    if isinstance(data, dict):
        if data.get("action") in FOLLOW_UP_ACTIONS:
            return True
        # Lists can stay open for contextual follow-up, but alarm,
        # reboot and other control workflows end after final actions.
        if result.get("domain") == "lists":
            return data.get("action") in {"show", "show_all", "add", "remove", "update"}

    return (
        result.get("domain")
        in CONVERSATIONAL_FOLLOW_UP_DOMAINS
    )


def is_silent_follow_up_timeout(speech_result):
    """
    Return True when an idle follow-up window ended normally.

    Silence after a completed conversational response means the user
    is finished. It is not an error and should not trigger another
    spoken prompt.
    """

    if not isinstance(speech_result, dict):
        return False

    return (
        speech_result.get("success") is False
        and speech_result.get("error")
        == "Microphone listening timed out."
    )
