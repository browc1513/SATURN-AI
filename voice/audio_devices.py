"""Optional device selection shared by wake-word detection, STT and ALSA playback.

Defaults stay unchanged. Select a microphone by a unique case-insensitive
substring of its PortAudio name rather than an index that changes on reconnect.
"""
import os
import subprocess


def configured_microphone_name():
    return os.environ.get("SATURN_MICROPHONE_NAME", "").strip()


def resolve_input_device(audio, name=None):
    """Return an input-capable PortAudio index, or None for the default."""
    name = configured_microphone_name() if name is None else name.strip()
    if not name:
        return None
    matches = []
    for index in range(audio.get_device_count()):
        info = audio.get_device_info_by_index(index)
        if info.get("maxInputChannels", 0) > 0 and name.casefold() in info["name"].casefold():
            matches.append(index)
    if len(matches) != 1:
        raise OSError(f"Configured microphone {name!r} matched {len(matches)} input devices; expected one.")
    return matches[0]


def speech_recognition_microphone(sr):
    if not configured_microphone_name():
        return sr.Microphone()
    # Enumerate again on every capture, so a Jabra USB reconnect may use
    # a different index without falling back to the wrong microphone.
    audio = sr.Microphone.get_pyaudio().PyAudio()
    try:
        index = resolve_input_device(audio)
    finally:
        audio.terminate()
    return sr.Microphone(device_index=index)


def alsa_device_arguments():
    device = os.environ.get("SATURN_AUDIO_OUTPUT_DEVICE", "").strip()
    return ["-D", device] if device else []


def main():
    """Print local diagnostics without capturing audio or playing a sound."""
    print("SATURN audio diagnostics (no recording or playback)")
    try:
        import pyaudio
        audio = pyaudio.PyAudio()
        try:
            print("PortAudio devices:")
            for index in range(audio.get_device_count()):
                info = audio.get_device_info_by_index(index)
                print(f"  {index}: {info['name']} (input={info['maxInputChannels']}, output={info['maxOutputChannels']})")
            print("Selected microphone:", resolve_input_device(audio) if configured_microphone_name() else "system default")
        finally:
            audio.terminate()
    except (ImportError, OSError, RuntimeError) as error:
        print(f"Microphone diagnostics unavailable: {error}")
    print("Selected ALSA output:", os.environ.get("SATURN_AUDIO_OUTPUT_DEVICE", "").strip() or "system default")
    try:
        subprocess.run(["aplay", "-L"], timeout=5, check=True)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"ALSA diagnostics unavailable: {error}")


if __name__ == "__main__":
    main()
