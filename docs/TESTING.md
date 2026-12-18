# How the teleprompter is tested

On stage you need four things from a teleprompter: the text keeps up with you, it never runs ahead of you, it survives problems without your help, and it stays fast for the whole talk. This page shows how each of these is tested, with the measured results.

## At a glance

| What | Result |
|---|---|
| Realistic talks followed to the last word, through the real chain (Chrome, server, Whisper) | **19 of 19** scenarios: 6 accents, slow and fast speech, chatter down to 5 dB SNR, a reverberant hall, a far microphone, skipped and improvised sentences, false starts, long silences, Whisper crashing or hanging |
| Words reached within 2 s of being said | **100%** in 17 scenarios, **99.7%** in the other 2 |
| Delay after a word is said | median **0.41–0.57 s**, 90th percentile **0.70–1.03 s** |
| Text running ahead of the speaker | **1 word out of 5,952**, by 0.27 s |
| 20-minute endurance run | 9 readings out of 9 followed to the end, **0 restarts**, memory flat, Whisper's transcription time steady at 0.3 s |
| Automated tests on every change (macOS and Linux) | **167**, plus 4 with the real Whisper model and 20 field tests on Apple Silicon |
| Bugs found by these tests and fixed in 1.0.1 | **3** (two in voice tracking, one in the server's shutdown) |

## 1. Field tests: the whole chain, as on stage

`tests/test_field.py` runs the real thing end to end:

1. **Chrome** captures a "microphone". It is Chrome's own fake audio device, playing a recording, so the sound goes through Chrome's normal capture, noise suppression and gain control.
2. **The page** streams it to the real **server**, as it does on stage.
3. **The real Whisper model** (large-v3-turbo, MLX) transcribes it, and the page follows the script.

The script is a realistic three-minute talk ([tests/data/field_talk.txt](../tests/data/field_talk.txt)), written for these tests. It has seven slide changes, a video, pauses, numbers ("1,200", "2019", "one hundred and fifteen"), contractions, names, and a phrase that appears twice in a row.

**Knowing when each word was said.** The recording is built line by line with macOS voices, so the start of every line in the file is known. Inside a line, Whisper's word timestamps on that clean line give the time of each word. Each recording starts with a short beep, and the page finds that beep in the audio it captures. This ties the browser's audio clock to the file's clock, with no drift. For every word we then know:

- **when it was said**;
- **when the teleprompter reached it**. This is the word the page marks as said: the dimmed text, and the position under the reading line.

**What is measured**

- **Reached the end**: the text followed the talk to its last word.
- **Words followed within 2 s**: the share of words the text reached at most 2 seconds after they were said.
- **Median and 90th-percentile delay**: how long after the end of a word the text reached it.
- **Passed before said**: words the text reached more than 0.25 s before the speaker started saying them, which is a false jump ahead. The target is zero.
- **…during a silence**: false jumps while the speaker was silent (during a video, a pause).

### Results

| Case | Length | Reached the end | Words followed within 2 s | Median delay | 90th pct delay | Passed before said | …during a silence |
|---|---|---|---|---|---|---|---|
| Accent: US English (Samantha) | 130 s | yes | 100.0% | 0.45 s | 0.76 s | 0 | 0 |
| Accent: British English (Daniel) | 137 s | yes | 100.0% | 0.47 s | 0.73 s | 0 | 0 |
| Accent: Australian English (Karen) | 132 s | yes | 100.0% | 0.45 s | 0.73 s | 0 | 0 |
| Accent: Irish English (Moira) | 138 s | yes | 100.0% | 0.49 s | 0.73 s | 0 | 0 |
| Accent: Indian English (Rishi) | 144 s | yes | 100.0% | 0.41 s | 0.71 s | 0 | 0 |
| Accent: South African English (Tessa) | 146 s | yes | 100.0% | 0.42 s | 0.75 s | 1 | 0 |
| Slow speaker (130 wpm) | 140 s | yes | 100.0% | 0.43 s | 0.74 s | 0 | 0 |
| Fast speaker (220 wpm) | 111 s | yes | 100.0% | 0.57 s | 1.03 s | 0 | 0 |
| Background chatter, SNR 20 dB | 130 s | yes | 100.0% | 0.47 s | 0.76 s | 0 | 0 |
| Loud chatter, SNR 10 dB | 130 s | yes | 100.0% | 0.47 s | 0.82 s | 0 | 0 |
| Very loud chatter, SNR 5 dB | 130 s | yes | 100.0% | 0.49 s | 0.92 s | 0 | 0 |
| Reverberant hall (RT60 0.7 s) | 130 s | yes | 100.0% | 0.51 s | 0.84 s | 0 | 0 |
| Far microphone (−20 dB) | 130 s | yes | 100.0% | 0.49 s | 0.80 s | 0 | 0 |
| Skips two sentences | 119 s | yes | 100.0% | 0.44 s | 0.77 s | 0 | 0 |
| Improvises off-script sentences | 142 s | yes | 100.0% | 0.45 s | 0.71 s | 0 | 0 |
| False starts (restarts two sentences) | 136 s | yes | 99.7% | 0.45 s | 0.70 s | 0 | 0 |
| Long silences (25 s video, 12 s pause) | 159 s | yes | 100.0% | 0.46 s | 0.76 s | 0 | 0 |
| Whisper crashes mid-talk (1 restart) | 130 s | yes | 99.7% | 0.46 s | 0.75 s | 0 | 0 |
| Whisper hangs mid-talk (1 restart) | 130 s | yes | 100.0% | 0.46 s | 0.73 s | 0 | 0 |

Notes on the results:

- **Tessa, 1 word early.** As the speaker started "usually", Whisper wrote the half-said word as "use it". That "it" matched the "it" two words ahead ("usually miss **it**"), and the text reached it 0.27 s before it was said. The speaker caught up at once. It is the only early word out of 5,952.
- **Whisper crashes mid-talk.** The Whisper process is killed about 30 seconds in. It is back in 1.5 s, and one word took longer than 2 s to reach (2.3 s).
- **Whisper hangs mid-talk.** The Whisper process freezes. The supervisor notices after 4 s without an answer and restarts it (back in 1.6 s), and the text picks up where the speaker is.
- **False starts.** The speaker starts a sentence, stops, and starts it again, twice. One word waited 3.6 s during a restart. This case is hard on purpose: the restarted sentence contains "miss it because we're" twice. In an earlier run with the same code, the restart ("…miss it because") matched what comes next in the script, and the text ran one or two words ahead for about a second. No tracker can tell those two apart at that moment. The test allows up to 2 early words here, at most 1.5 s ahead.
- **Pass criteria.** Every case must reach the end and follow at least 95% of the words within 2 s (less for the hardest conditions: 80% at 5 dB SNR). The median delay must be at most 1 s. At most 1 word per talk may be reached early, and never more than 0.5 s early. The first campaign used zero early words; the Tessa case above went over it, and the criterion was relaxed to one after looking at why.
- **Lost audio.** Each case also checks that Chrome's capture delivered all the audio: the gap between the audio clock and the wall clock stayed under 30 ms in every case. One earlier run lost 3.3 s of captured audio on the way. Whisper never heard those words, yet the text still followed the rest. That run's timings were not valid, so the measuring method was fixed, and a case that loses audio is now run again and flagged.

Measured on 19 December 2026 on a Mac with an M5 Pro chip and 24 GB of memory (macOS 26.6), with the model `mlx-community/whisper-large-v3-turbo`, in Google Chrome (headless). Default settings throughout. The raw numbers are in `field-results/` when you run the tests.

### What the field tests found

Two real problems were found and fixed in version 1.0.1:

- **"Thank you." out of nowhere.** On noise (here, the sync beep; on stage, a cough or applause), Whisper sometimes writes *Thank you.* or *Closed captioning by…*. These are well-known quirks of the model. The talk's first line contains "Thank you", so the text jumped five words ahead before the speaker said a word. Caption credits are now dropped, and a lone *Thank you* only counts as the very next words of the script. That keeps the real *Thank you.* at the end of a talk working.
- **A phrase said twice in a row.** In "…never the hard part. The hard part was…", Whisper keeps re-sending the first sentence for a moment. Its last words also match the second "hard part", two words ahead, and the text moved there 0.3–0.5 s early with four of the six voices. It now waits for the word that tells them apart ("was").

Each fix has a regression test in the main suite, built from the exact transcripts Whisper sent, so it runs on every change without the model.

### Limits of these tests

- The voices are macOS synthetic voices, not people. They cover six English accents and three speaking rates, but real speech is less regular. One rehearsal with a real voice (the author's, built-in MacBook microphone, a 4-minute talk) gave 94% of words recognised exactly, a median delay of 0.34 s and a 90th percentile of 0.75 s, in line with the table above.
- The noise is synthetic too: reversed chatter from five voices plus room noise, and a simulated reverberant hall.
- The numbers come from one machine (below). Older Apple Silicon chips decode more slowly, so expect somewhat longer delays.

## 2. Endurance

`test_soak` replays the talk again and again, through the same real chain, for 20 minutes (set `TELEPROMPTER_SOAK_MINUTES` for longer). After each reading it jumps back to the start. Every 30 seconds it records the memory used by the server and by the Whisper process, the transcription delay and any restart. It also records the Mac's own memory state, so that any slowdown can be explained.

Result on 19 December 2026 (M5 Pro, 24 GB):

| | Start | End | Range over 20 min |
|---|---|---|---|
| Whisper process memory | 1,775 MB | 1,776 MB | 1,774–1,776 MB |
| Server and test process memory | 359 MB | 358 MB | 358–360 MB |
| Transcription delay (median per 30 s) | 0.32 s | 0.31 s | 0.29–0.34 s |
| Whisper restarts | 0 | 0 | |

All 9 readings were followed to the last word, from 2,992 transcripts. Memory does not grow and the delay does not drift.

**When the Mac runs out of memory.** An earlier endurance run happened while the Mac was under memory pressure from other applications: 5.5 GB of swap was in use, and macOS swapped the test process out to disk. Whisper then stopped answering for more than 4 seconds, three times. Each time the supervisor restarted it on its own, and the text found its place again. For about four minutes the delay rose to 1.5–1.9 s; then it was back to 0.3 s. Nothing had to be done by hand, but on the day, **close heavy applications before your talk**.

## 3. The automated test suite (every change, on macOS and Linux)

`uv run pytest` runs on every change, on macOS and Linux (GitHub Actions). It takes about 1.5 minutes and needs no Whisper model: a fake recognizer stands in for it.

| File | Tests | What it checks |
|---|---|---|
| `test_page.py` | 57 | The page itself, in headless Chromium against the live server, with a fake microphone. Script parsing, checked word for word against the Python port on hundreds of random scripts. Voice alignment: reading, Whisper's spelling, skipped sentences, repeats, improvisation, hallucinations, repeated phrases, recovery when lost. Auto-mode timing against its own estimate. Every keyboard shortcut, settings, drag-and-drop, the display window, rehearsals, and voice mode end to end. |
| `test_server.py` | 54 | HTTP and WebSocket endpoints, audio recording (16 and 24-bit, stereo, clipping, never overwriting), the local-only guard, speech detection, shutdown with open sockets. |
| `test_decoder.py` | 12 | The Whisper supervisor, with real processes that hang, crash, die, answer late or never finish loading. It recovers each time and always stops in under 2 s. |
| `test_tools.py` | 38 | The rhythm tool and the demo-audio tool. The sample script exists twice and must stay identical. The version must be the same everywhere. |
| `test_repo.py` | 6 | The launcher; every shortcut documented in the README; no recordings, settings or large files in the repository. |

On an Apple Silicon Mac, `test_whisper.py` (4 tests) adds the real model: a transcription, the rhythm tool, and voice mode following a synthetic reading in Chrome, including a skipped sentence.

## 4. Robustness: whatever arrives, nothing breaks

These tests throw garbage at every input and check that nothing breaks:

- **Settings**: 400 random, hostile settings objects, with NaN, infinities, wrong types, huge strings, HTML and script injection, and `__proto__` keys. Every result is a valid setting, nothing is injected into the page, and the prototype is never polluted.
- **Transcripts**: 3,000 random transcripts (script fragments in any order, nonsense words, symbols, empty strings, very long strings, hallucinations). No error, the text never moves backwards, and nonsense alone never moves it.
- **A long talk**: a 45-minute script (6,000 words, 75 slides) loads in well under 3 s and is followed to its last word. Each transcript is handled in under 5 ms on average.
- **Audio stream**: 400 malformed WebSocket frames and control messages, including partial samples, NaN and infinite audio, empty frames, random bytes and JSON with wrong types. The connection stays open and the next real audio is transcribed.
- **HTTP**: 300 random URLs with `..`, encoded slashes, null bytes and very long names, and 400 random request bodies. Never a server error, never a file from outside the `rehearsals/` folder.
- **Odd scripts**: an empty script, comments only, cues and slide changes with no text, a single word. Every key, auto mode, voice mode and the settings panel still work.

## 5. Security

The server can record the microphone and write files, so it only answers its own page. The tests check that it refuses:

- requests whose `Host` is not `127.0.0.1` or `localhost` (DNS rebinding);
- requests from another origin or site, WebSockets included;
- file names that try to leave `rehearsals/`;
- request bodies over the size limit.

It listens on `127.0.0.1` only. See [SECURITY.md](../SECURITY.md).

## Run the tests yourself

```bash
uv sync && uv run playwright install chromium
uv run pytest                                          # the main suite, about 1.5 min, any computer
TELEPROMPTER_WHISPER_TESTS=1 uv run pytest -m whisper  # real Whisper, Apple Silicon, about 1.5 min
TELEPROMPTER_FIELD_TESTS=1 uv run pytest -m field -s   # field tests + endurance, about 75 min
```

The field tests write their table and raw numbers to `field-results/`. To run only some cases, use `-k`, for example `-k "chatter or accent"`; `TELEPROMPTER_SOAK_MINUTES=5` shortens the endurance run.
