# Phase 1.4 — System reliability

This phase verifies the existing SATURN features, fixes reliability gaps and
prepares a repeatable household acceptance test. No service changes, merge or
deployment are required to run the automated tests.

## Software changes

- Alarm stop invalidates the active playback generation and clears its shared
  ringing state. Cleanup belonging to an older generation cannot remove a new
  alarm. Stale heartbeat generations are invalidated; heartbeat writes are
  throttled to five seconds instead of writing on every audio poll.
- Snooze checks that the expected alarm is still the only ringing sound,
  persists the replacement before stopping it, preserves its tone/playback
  policy, and rejects invalid durations. Explicit stop works even when
  scheduled-alarm JSON is damaged. A nonmatching or ambiguous alarm time is
  not silently substituted with another scheduled alarm.
- Custom-tone playback falls back to the installed default or platform beep
  on Linux when its file is missing or playback fails. Device failures are
  logged and retries are paced. A terminal bell is a last-resort indication,
  not a guarantee that a disconnected physical speaker produces a sound.
- Reboot remains opt-in, Linux-only and uses the existing fixed command.
  Confirmation is scoped, expires, and is cleared after unrelated turns,
  cancelled requests or abandoned voice exchanges. An existing pending reboot
  timer is not duplicated inside the same runtime.
- Personal memory serializes the read/insert decision using SQLite's
  `BEGIN IMMEDIATE` transaction. JSON writes keep the existing lock and atomic
  replacement and attempt directory fsync on POSIX. Both corrupted alarm and
  matrix storage fail without silently replacing records.
- Real multi-process tests exercise independent writes and claims. The test
  configuration redirects runtime stores and tone discovery into temporary
  directories before test-module imports, disables real reboot/alarm monitor
  behavior, and clears machine-specific voice configuration.

## Audio configuration (optional)

No audio-device setting is changed by this phase. Both inputs and outputs
continue using their operating-system defaults unless explicitly configured.

Run the following on the Pi, under the same account as SATURN's voice service.
This diagnostic only enumerates devices; it does not record or play anything:

```sh
python -m voice.audio_devices
```

If defaults are unreliable, use the printed device names to configure the
voice service:

| Environment variable | Meaning |
| --- | --- |
| `SATURN_MICROPHONE_NAME` | A unique case-insensitive substring of the intended input-capable PortAudio device name, e.g. a Jabra model name. Both wake-word and speech recognition re-enumerate the device before opening it. |
| `SATURN_AUDIO_OUTPUT_DEVICE` | The exact ALSA PCM name reported by `aplay -L` (e.g. a verified `plughw:CARD=...` or PipeWire-compatible PCM). Both Piper playback and the Linux alarm player use this name. |

Do not guess a numeric index or an ALSA name. For a missing/ambiguous configured
microphone SATURN does not silently choose a different microphone; wake-word
capture retries with increasing delays up to 10 seconds. A wedged TTS audio
player is terminated after the WAV's expected duration plus 15 seconds so
subsequent speech can recover. An unplugged output still requires reconnecting
it or restoring a working operating-system default.

## Automated verification

Use a development checkout, not the running Pi service or its production
storage, and install the usual project development and API dependencies
(`requirements-dev.txt`, `requirements-math.txt`,
`requirements-analysis.txt`, `requirements-storage.txt`, FastAPI and httpx).

```sh
python -m pytest -q
```

The new reliability cases generate harmless WAVs in temporary storage, use
fake audio subprocesses and reboot executors, and exercise real filesystem
and SQLite contention across spawned Python processes. They never actually
reboot the machine or require a microphone.

## Pi / household acceptance checklist — after all of Phase 1 is ready

Record the deployed Git SHA, date, voice-service user, installed PWA version,
and audio device names. Back up the real SATURN lists, alarm, matrix and memory
stores using a consistent stopped-service backup (or SQLite's backup API).
Do not overwrite existing household data with the temporary test fixtures.

| Check | Steps and expected result | Live status |
| --- | --- | --- |
| Custom alarm tones | Select a known WAV via PWA and voice; preview on the phone; schedule a short test alarm, confirm it sounds on Jabra, and test a missing test-only tone fallback. | Pending |
| Alarm stopping and snoozing | Set a near-future noncritical alarm; say "stop" without wake word; repeat via PWA; snooze by voice and PWA and confirm one replacement with the same tone/mode; wait for a timed reminder to stop itself. | Pending |
| Vocal reboot | Test request, cancel, timeout and unrelated follow-up. Only when ready for an intentional restart, explicitly confirm once; verify services return and saved data remains. Never use an important running experiment or scheduled alarm for this test. | Pending |
| Jabra input/output | Run diagnostics; wake, ask and receive audio replies; repeat from several normal household locations; reconnect USB/audio and confirm wake and replies recover; test simultaneous alarm and speech. | Pending |
| Persistent personal memory | Store a harmless test fact by voice, read via phone, restart the service, recall again, then forget the test fact and verify it stays deleted. | Pending |
| Cross-process safety | With both services running, create test lists/matrices/alarms from separate interfaces and confirm both views see every distinct item. Clean up the test records afterward. | Pending live |
| System-wide regression | Run the development test suite; verify math, time, weather, voice, lists, matrices, alarms, web and memory paths on the deployed services. | Pending live |
| Household acceptance | Use normal household tasks over a day; include silence, background noise, long questions, disconnected network/audio, app refresh/reopen and service restart. Log any unexpected behavior before marking the phase accepted. | Pending |

## Remaining limits

- Two JSON files (alarm records and playback state) are not a single database
  transaction. A process or power failure precisely between the two writes can
  still leave a saved snooze with the old playback state; the persisted
  replacement and duplicate-snooze check aid recovery.
- Due alarms are marked fired before the playback worker starts. A process
  failure in that gap or an unavailable physical audio device cannot guarantee
  audible delivery. Real alarm reliability must be checked on the Pi; use a
  separate backup for critical wake-up or time-sensitive alarms.
- Reboot scheduling deduplication is per runtime process, while session
  confirmations remain intentionally process-local.
- The existing Google Web Speech backend is still network-dependent;
  device reconnect does not guarantee speech recognition in noisy rooms.
- Full household acceptance is a live-device task and is not completed by
  passing automated tests.
