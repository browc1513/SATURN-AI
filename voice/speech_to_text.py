"""
S.A.T.U.R.N. Speech-to-Text

Push-to-talk speech recognition for the desktop GUI.

Current v1 backend:
    SpeechRecognition + Google Web Speech API

The microphone is activated only when the user presses the Talk button.
No continuous listening or wake-word detection is performed.
"""

import threading
import math

from voice.audio_devices import speech_recognition_microphone

_MICROPHONE_LOCK = threading.Lock()
DEFAULT_RECOGNITION_TIMEOUT = 8.0


try:
    import speech_recognition as sr
except ImportError:
    sr = None


DEFAULT_LANGUAGE = "en-US"


def listen_once(
    timeout=5,
    phrase_time_limit=15,
    language=DEFAULT_LANGUAGE,
    pause_threshold=1.25,
    phrase_threshold=0.25,
    non_speaking_duration=0.5,
    ambient_duration=0.4,
    recognition_timeout=DEFAULT_RECOGNITION_TIMEOUT,
    cancel_event=None,
):
    """
    Listen for one spoken request and return a structured result.

    Returns:
        {
            "success": bool,
            "text": str,
            "response": str,
            "error": str | None
        }
    """

    if sr is None:
        return {
            "success": False,
            "text": "",
            "response": (
                "Speech recognition is not installed yet. "
                "Install it with: "
                "python -m pip install \"SpeechRecognition[audio]\""
            ),
            "error": "speech_recognition is not installed.",
        }

    def cancelled():
        return cancel_event is not None and cancel_event.is_set()

    stopped = {
        "success": False, "text": "", "response": "",
        "error": "Microphone listening cancelled.",
    }
    if cancelled():
        return stopped

    try:
        seconds = float(recognition_timeout or DEFAULT_RECOGNITION_TIMEOUT)
        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return {
            "success": False, "text": "", "response": "Speech timing configuration is invalid.",
            "error": "Recognition timeout must be a positive number.",
        }

    recognizer = sr.Recognizer()
    recognizer.operation_timeout = seconds

    recognizer.dynamic_energy_threshold = True
    recognizer.pause_threshold = float(
        pause_threshold
    )
    recognizer.phrase_threshold = float(
        phrase_threshold
    )
    recognizer.non_speaking_duration = float(
        non_speaking_duration
    )

    if (
        recognizer.non_speaking_duration
        > recognizer.pause_threshold
    ):
        return {
            "success": False,
            "text": "",
            "response": (
                "Speech timing configuration is invalid."
            ),
            "error": (
                "Non-speaking duration cannot exceed "
                "the pause threshold."
            ),
        }

    try:
        with _MICROPHONE_LOCK:
            if cancelled():
                return stopped
            with speech_recognition_microphone(sr) as source:
                recognizer.adjust_for_ambient_noise(
                    source, duration=float(ambient_duration)
                )
                if cancelled():
                    return stopped
                audio = recognizer.listen(
                    source, timeout=timeout, phrase_time_limit=phrase_time_limit
                )

    except sr.WaitTimeoutError:
        return {
            "success": False,
            "text": "",
            "response": (
                "I didn't hear anything. Please try again."
            ),
            "error": "Microphone listening timed out.",
        }

    except OSError as error:
        return {
            "success": False,
            "text": "",
            "response": (
                "I couldn't access a microphone. Check your audio "
                "device and microphone permissions."
            ),
            "error": str(error),
        }

    except Exception as error:
        return {
            "success": False,
            "text": "",
            "response": (
                "Something went wrong while opening the microphone."
            ),
            "error": str(error),
        }

    if cancelled():
        return stopped
    try:
        text = recognizer.recognize_google(
            audio,
            language=language,
        )

        if cancelled():
            return stopped
        return {
            "success": True,
            "text": text,
            "response": text,
            "error": None,
        }

    except sr.UnknownValueError:
        return {
            "success": False,
            "text": "",
            "response": (
                "I heard you, but I couldn't understand what was said."
            ),
            "error": "Speech was not understood.",
        }

    except sr.RequestError as error:
        return {
            "success": False,
            "text": "",
            "response": (
                "Speech recognition could not reach its online "
                "recognition service. Check your internet connection."
            ),
            "error": str(error),
        }

    except Exception as error:
        return {
            "success": False,
            "text": "",
            "response": (
                "Something went wrong while converting speech to text."
            ),
            "error": str(error),
        }
