import time
from pathlib import Path

import numpy as np
import pyaudio
from openwakeword.model import Model
from voice.audio_devices import resolve_input_device


RATE = 16000
CHANNELS = 1
CHUNK = 1280
THRESHOLD = 0.5

MODEL_PATH = (
    Path(__file__).resolve().parent
    / "models"
    / "hey_saturn.onnx"
)


def create_wake_model():
    """
    Load and return the custom Hey Saturn wake-word model.
    """

    return Model(
        wakeword_models=[str(MODEL_PATH)],
        inference_framework="onnx",
    )


def wait_for_wake_word(
    model,
    interrupt_check=None,
):
    """
    Listen until Hey Saturn is detected.

    The microphone stream is closed before returning so another
    subsystem, such as speech-to-text, can safely use the microphone.

    Returns:
        {
            "wakeword": str,
            "score": float
        }
    """

    # If an alarm is already active, switch modes even when no USB
    # microphone is connected.
    if interrupt_check is not None and interrupt_check():
        model.reset()
        return None

    audio = pyaudio.PyAudio()
    stream = None
    try:
        index = resolve_input_device(audio)
        selection = {"input_device_index": index} if index is not None else {}
        stream = audio.open(
            format=pyaudio.paInt16,
            channels=CHANNELS,
            rate=RATE,
            input=True,
            frames_per_buffer=CHUNK,
            **selection,
        )
        print("Waiting for 'Hey Saturn'...")
        while True:
            if (
                interrupt_check is not None
                and interrupt_check()
            ):
                model.reset()

                return None

            audio_bytes = stream.read(
                CHUNK,
                exception_on_overflow=False,
            )

            audio_frame = np.frombuffer(
                audio_bytes,
                dtype=np.int16,
            )

            prediction = model.predict(
                audio_frame
            )

            for wakeword, score in prediction.items():
                if score >= THRESHOLD:
                    print(
                        f"Wake word detected! "
                        f"{wakeword} score={score:.3f}"
                    )

                    model.reset()

                    return {
                        "wakeword": wakeword,
                        "score": float(score),
                    }

    finally:
        try:
            if stream is not None:
                try:
                    stream.stop_stream()
                finally:
                    stream.close()
        finally:
            audio.terminate()


def main():
    """
    Standalone wake-word test.
    """

    print("Loading openWakeWord...")
    print(f"Model: {MODEL_PATH}")

    model = create_wake_model()

    print("Listening for 'Hey Saturn'...")
    print("Press Ctrl+C to stop.\n")

    try:
        while True:
            wait_for_wake_word(
                model
            )

            # Preserve the behavior of the original known-good
            # standalone listener.
            time.sleep(1)

    except KeyboardInterrupt:
        print(
            "\nStopping wake-word listener..."
        )


if __name__ == "__main__":
    main()
