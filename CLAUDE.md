# Notes for an AI coding assistant

Read `README.md` first for what this is and how a person uses it. This file covers how it works and how to change it safely.

## Typical requests and where to go

- **"Load my talk."** Write it into `script.txt` using the format in the README. Turn slide changes into `>>> CLICK n · short label` lines and stage directions into `[...]` lines. Keep the spoken text exactly as the person will say it. Then ask them to reload the page.
- **"Whisper keeps mishearing X."** Add a line `heard = scriptword` under Settings → Voice → Aliases. You can also edit `DEFAULTS.aliases` in `teleprompter.html`. Put proper names under Settings → Voice → Proper names (`glossary`).
- **"Make auto mode match my pace."** Have them record a rehearsal (`R` … `R`). Then run `uv run python tools/make_rhythm.py rehearsals/<id>/mic-original.wav --start … --end …` and restart.
- **"It doesn't start."**
  - Check that `uv` is installed and that the Mac has Apple Silicon (`uname -m` = `arm64`).
  - Check whether port 8766 is busy (`lsof -iTCP:8766`).
  - Look at the Terminal output.
  - The first launch downloads about 1.6 GB, the model `mlx-community/whisper-large-v3-turbo`.

## Architecture

- **`server.py`** (aiohttp, 127.0.0.1:8766). `make_app(data_dir, decoder)` builds the app; `main()` parses `--port`, `--open`, `--data-dir`.
  - The data folder (default: next to `server.py`; `--data-dir` or `TELEPROMPTER_DATA_DIR`) holds `script.txt`, `settings.json`, `rhythm.json` and `rehearsals/`. Without its own `script.txt`, the sample next to `server.py` is served.
  - `local_only` middleware: refuses any request whose `Host` is not 127.0.0.1/localhost, whose `Origin` is not the page's own, or whose `Sec-Fetch-Site` is cross-site or same-site. Keep it in front of every route, WebSockets included.
  - Endpoints:
    - `GET /`: serves `teleprompter.html`. `GET /script.txt`.
    - WebSocket `/asr`: 16 kHz mono float32 PCM from the page. Every ~0.25 s the server decodes the last `window` seconds (default 5 s) with Whisper and sends back `{"type":"hyp","text":…}`. While Whisper is not ready it sends `{"type":"status"}` (loading, downloading, restarting, unavailable).
      - A simple RMS voice-activity check skips silence and keeps decoding for 1.5 s after speech ends.
      - Text messages it accepts: `config` (vad, window), `prompt` (the glossary given to Whisper as `initial_prompt`), and `record` (start or stop `whisper-16k.wav`). Malformed messages and frames are ignored.
    - WebSocket `/raw`: untouched mic audio at its native rate and channel count, written as 24-bit WAV (`mic-original.wav`).
    - `/api/settings` (GET and POST, mirrored to `settings.json`), `/api/rehearsal` (POST journal), `/api/rehearsals` and `/api/rehearsals/{id}/{file}`, `/api/rhythm` (`rhythm.json`, or 204 if none), `/api/health`.
  - On shutdown, open WebSockets are closed (otherwise aiohttp would wait for them).
- **Whisper isolation.** `Decoder` runs the recognizer in a spawned worker process, started in the background (the page is served meanwhile). Each request has a sequence number. If the worker gives no answer within 4 s, or crashes, it is killed and restarted.
  - `Decoder(transcriber)` takes any picklable `(audio, prompt) -> str` function: the tests pass fakes (`tests/fakes.py`). The default is `transcribe()` (MLX Whisper). Without `mlx_whisper` installed, the state is `"unavailable"` and the rest works.
  - `TELEPROMPTER_TEST_HANG=n` and `TELEPROMPTER_TEST_CRASH=n` (or `hang_at`/`crash_at`) simulate a hang or a crash on the n-th decode, once.
  - `TELEPROMPTER_MODEL` overrides the model.
- **`teleprompter.html`** is a single file with no build step and no dependencies. Keep it that way. Its functions and state are globals: the tests call them from the page.
  - `parse()` turns the script into blocks; `build()` turns them into ITEMS (words, clicks, cues) and PASSAGES.
  - The words that count (`WORDS`) are the whitespace-split words of the text lines, excluding `[…]`. `script_words()` in `tools/make_rhythm.py` is an exact port (JavaScript whitespace and `.` included); a test compares both on hundreds of random scripts. Change both together.
  - **Voice alignment** (`bestEnd` and related code) is a local Smith-Waterman alignment of the latest Whisper hypothesis against the script tokens.
    - Tokens are lowercased. Contractions are expanded, aliases applied, thousands separators dropped, and numbers turned into words.
    - The search runs forward from the current position. A penalty applies to heard words that come after a candidate match.
    - A back-check rejects matches that only repeat text already said.
    - `contAhead` accepts short continuations (up to 6 words) on less evidence.
    - After 4 s with no match, a wider search runs with a stricter threshold.
  - **Auto mode** uses words-per-minute per passage (`wpmByPassage`) and pauses per cue (`holds`). With a rhythm profile (`S.profile.wordDur`), it replays per-word durations instead. `estimate()` must stay consistent with `tickAuto()` (a test runs one against the other).
  - **Display window** (`?view=display`, opened with `D`) is synced through a BroadcastChannel and does its own smooth scrolling. A Worker-based clock keeps it stepping when the control tab is in the background.
  - **Loading a script**: `script.txt` from the server, a file dropped on the control window (drag-and-drop handler next to `setScript()`), or Settings → Script. Dropped or pasted scripts are kept in localStorage (`teleprompter.script`) until "Default script".
  - **Settings** live in localStorage under the `teleprompter.` prefix, plus `settings.json` on the server. Everything read from outside goes through `sanitize()` (known keys, right types, allowed choices): add new settings to `DEFAULTS` (or to `sanitize()` for the few that are not there), or they will be dropped.
  - A raw recorder opens the native-format mic stream **before** the Whisper stream, because Chrome shares the device format between streams.

## Tests

```bash
uv run pytest                                          # everything (≈ 1 min), fake Whisper
TELEPROMPTER_WHISPER_TESTS=1 uv run pytest -m whisper  # real Whisper on a synthetic reading (Apple Silicon)
uv run ruff check . && uv run ruff format --check . && uv run mypy && npx eslint .
```

- `tests/test_server.py`: HTTP, WebSockets, recordings, the local-only guard (aiohttp test client, `FakeDecoder`).
- `tests/test_decoder.py`: the Whisper supervisor with real subprocesses (hang, crash, restart, stale answers).
- `tests/test_tools.py`: `make_rhythm.py`, `make_demo_audio.py`, and consistency checks (sample script, versions).
- `tests/test_page.py`: the page in headless Chromium (Playwright; falls back to installed Google Chrome) against the live server, with a fake microphone (`--use-file-for-fake-audio-capture`).
- `tests/test_repo.py`: launcher, README shortcuts, no private data or large files tracked.
- `tests/test_field.py` (with `tests/field.py`, `tests/data/field_talk.txt`): the whole chain measured with the real Whisper, Apple Silicon only, about 75 min (`TELEPROMPTER_FIELD_TESTS=1 uv run pytest -m field -s`). Recordings are built line by line with `say`; word times come from Whisper word timestamps on each clean line; a beep at 1 s syncs the page's wall clock with the file. Results go to `field-results/` (ignored by git); `docs/TESTING.md` publishes them. After changing the voice alignment, run at least the accent cases and the false-start case.
- To make synthetic speech: `uv run python tools/make_demo_audio.py --out x.wav` (macOS `say`; `--skip n` drops a sentence). Recordings made with macOS voices are not committed.

## Known limits

- Local Whisper needs macOS on Apple Silicon, because of MLX. On other machines you could pass a faster-whisper function to `Decoder`; the rest stays the same.
- English only (`language="en"` in `transcribe()`). Other languages would need that changed, plus `numWords`, `CONTRACTIONS` and `STOP` in the HTML.
- The last word before a long silence is sometimes confirmed only when speech resumes. This is harmless, because the next text is already visible.
