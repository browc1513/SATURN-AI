# Phase 1.3 — Voice and conversation refinement

## Behavior

- Keep display text intact and generate separate speech text, including explicit
  subsystem speech summaries. Strip common Markdown, links, emoji, citations,
  and verbalize common mathematical notation; complex symbolic expressions
  may still need a custom speech summary.
- The voice runtime opens a bounded follow-up window after successful
  conversational replies or explicit clarification requests. Silence ends the
  exchange without a spoken error. Conversation history is scoped to a session.
- An incomplete list instruction asks which existing list to use. Pending
  clarification expires after 30 seconds, and is discarded when the voice
  exchange ends or is cancelled. No list is created implicitly.
- Say "stop", "cancel", "stop searching", "stop generating", or "stop
  talking" during active voice generation or speech. Only whole phrases count.
  The web app also has a Stop button for its own active chat request.
- Cancellation closes active Ollama streaming and search/page HTTP connections
  and stops subsequent work. DNS/connect/TLS setup can still take its normal
  timeout, and remote service behavior is outside SATURN's control. Cancellation
  does not undo an already committed list, alarm, or other change.
- The wake-word runtime uses the existing Google Web Speech backend for
  recognition, including stop monitoring; this is not offline recognition.
  Microphone and speaker quality, background noise and echo affect reliability.

## Timing configuration

All values are environment variables; times are seconds.

| Variable | Default |
| --- | ---: |
| SATURN_VOICE_COMMAND_TIMEOUT | 10 |
| SATURN_VOICE_COMMAND_PHRASE_LIMIT | 30 |
| SATURN_VOICE_FOLLOW_UP_TIMEOUT | 8 |
| SATURN_VOICE_FOLLOW_UP_PHRASE_LIMIT | 20 |
| SATURN_VOICE_PAUSE_THRESHOLD | 1.25 |
| SATURN_VOICE_PHRASE_THRESHOLD | 0.25 |
| SATURN_VOICE_NON_SPEAKING_DURATION | 0.5 |
| SATURN_VOICE_AMBIENT_DURATION | 0.4 |
| SATURN_VOICE_MAX_FOLLOW_UP_TURNS | 8 |

The follow-up turn limit can be set from 1 to 50. Restart the process to
apply changes. The desktop push-to-talk uses the command timing settings.

## Pi acceptance checks (after Phase 1 deployment)

1. Wake SATURN and ask a long question with natural pauses. Change timing
   values and repeat.
2. Ask about a mathematical expression and a reply containing links and emoji.
   Confirm readable speech and unchanged text.
3. Ask to add an item to "my list", name an existing list, and check the
   item. Repeat with a missing list and with a cancelled clarification.
4. Ask a question, follow up without another wake word, then let the window
   close silently. Check that unrelated background speech does not stop replies.
5. Stop a long spoken reply, long Ollama generation, and live web search.
   Confirm SATURN returns to wake-word listening. Try the web app's Stop button.
6. Verify alarm stop/snooze and reboot confirmation still work.
7. Refresh the installed PWA on phone and desktop to confirm asset version 13.
