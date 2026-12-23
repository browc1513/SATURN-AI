"""Keep regression testing separate from household data and real hardware."""
import tempfile
from pathlib import Path

import pytest


SATURN_MODEL_ENVIRONMENT_VARIABLES = (
    "SATURN_LOCAL_MODEL_ENABLED",
    "SATURN_LOCAL_MODEL_NAME",
    "SATURN_LOCAL_MODEL_URL",
    "SATURN_LOCAL_MODEL_TIMEOUT",
    "SATURN_LOCAL_MODEL_SYSTEM_PROMPT",
    "SATURN_MEMORY_DATABASE",
    "SATURN_MEMORY_ENABLED",
    "SATURN_REBOOT_ENABLED",
    "SATURN_VOICE_MAX_FOLLOW_UP_TURNS",
    "SATURN_VOICE_COMMAND_TIMEOUT",
    "SATURN_VOICE_COMMAND_PHRASE_LIMIT",
    "SATURN_VOICE_FOLLOW_UP_TIMEOUT",
    "SATURN_VOICE_FOLLOW_UP_PHRASE_LIMIT",
    "SATURN_VOICE_PAUSE_THRESHOLD",
    "SATURN_VOICE_PHRASE_THRESHOLD",
    "SATURN_VOICE_NON_SPEAKING_DURATION",
    "SATURN_VOICE_AMBIENT_DURATION",
    "SATURN_MICROPHONE_NAME",
    "SATURN_AUDIO_OUTPUT_DEVICE",
)


def pytest_configure(config):
    # Import-time API instances must be isolated too, not just tests after
    # collection. Each test can still override an individual path with
    # its own tmp_path/monkeypatch fixture.
    temp = tempfile.TemporaryDirectory(prefix="saturn-regression-")
    root = Path(temp.name)
    patch = pytest.MonkeyPatch()
    config._saturn_temp = temp
    config._saturn_patch = patch
    for variable in SATURN_MODEL_ENVIRONMENT_VARIABLES:
        patch.delenv(variable, raising=False)
    patch.setenv("SATURN_DISABLE_ALARM_MONITOR", "true")
    patch.setenv("SATURN_REBOOT_ENABLED", "false")
    patch.setenv("SATURN_MEMORY_DATABASE", str(root / "memory.db"))
    patch.setenv("SATURN_ALARM_TONES_DIR", str(root / "tones"))
    patch.setenv("SATURN_DEFAULT_ALARM_TONE", "Saturn Alarm 1")

    from assistant_tools import alarm_playback, alarm_tool, eisenhower_tool, list_tool
    patch.setattr(alarm_playback, "DATA_DIR", str(root))
    patch.setattr(alarm_playback, "ALARM_PLAYBACK_STATE_FILE", str(root / "playback.json"))
    patch.setattr(alarm_tool, "DATA_DIR", str(root))
    patch.setattr(alarm_tool, "ALARMS_FILE", str(root / "alarms.json"))
    patch.setattr(list_tool, "DATA_DIR", str(root))
    patch.setattr(list_tool, "LISTS_FILE", str(root / "lists.json"))
    patch.setattr(eisenhower_tool, "MATRICES_FILE", root / "matrices.json")


def pytest_unconfigure(config):
    patch = getattr(config, "_saturn_patch", None)
    if patch is not None:
        patch.undo()
    temp = getattr(config, "_saturn_temp", None)
    if temp is not None:
        temp.cleanup()
