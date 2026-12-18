# Local Teleprompter

**A free teleprompter for your Mac that follows your voice.** Speak, and the text moves with you. Stop, and it waits. Everything runs on your computer: no account, no subscription, no cloud.

[![CI](https://github.com/Timmor77/local-teleprompter/actions/workflows/ci.yml/badge.svg)](https://github.com/Timmor77/local-teleprompter/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![macOS · Apple Silicon](https://img.shields.io/badge/macOS-Apple%20Silicon-black)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

![The teleprompter during a talk: words already said are dimmed, an orange marker says when to change slides](docs/main.png)

It was built for a real TED-style talk (4 minutes, with slides, videos and a live demo) and used on stage. Since then it has been [tested end to end with the real Whisper model](docs/TESTING.md): 19 realistic talks (six accents, background chatter, a reverberant hall, skipped and improvised sentences, Whisper crashing mid-talk) were all followed to the last word. The text reached words a median 0.4–0.6 s after they were said, and ran ahead of the speaker on 1 word out of 5,952.

## Why this one

- **It follows your voice.** [Whisper](https://github.com/openai/whisper) runs locally on the Mac's chip and listens. The text keeps up with you. If you skip a sentence, it catches up as soon as it hears the next one. If you improvise, it waits. During videos and silences, nothing moves.
- **It knows your slides.** One line in your script marks each slide change. A big orange marker tells you when to press the clicker.
- **It can learn your pace.** Record a rehearsal and auto mode replays your own rhythm, passage by passage or even word by word.
- **It is built for the stage.** A mirrored window for teleprompter glass, foot pedal and clicker support, automatic recovery if speech recognition fails, and the screen never goes to sleep.
- **It is private.** After the first launch it works offline. Nothing leaves your computer.

## Quick start

You need a Mac with Apple Silicon (M1 or later), Google Chrome, and [uv](https://docs.astral.sh/uv/) (a Python installer):

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

1. **Download** this repository: green **Code** button → **Download ZIP**, then unzip it. Or `git clone` it.
2. **Double-click `Start Teleprompter.command`.** If macOS refuses to open it, right-click it, choose **Open**, then confirm.
   Chrome opens http://127.0.0.1:8766/. Allow microphone access when Chrome asks.
   The first launch takes a few minutes: it installs packages and downloads Whisper (about 1.6 GB). Later launches take a few seconds.
3. **Load your talk.** Drag your `.txt` file onto the teleprompter window, or replace the text in `script.txt` and reload the page.

Then press `3` for voice mode and start talking. Press `?` for all shortcuts and `S` for settings. To stop the teleprompter, close the Terminal window.

## Three ways to scroll

| Mode | Key | What moves the text |
|---|---|---|
| **Voice** | `3` | Your voice, through Whisper (large-v3-turbo) running locally. |
| **Auto** | `2` | A speed per passage (slide), with automatic pauses at cues like `[VIDEO]` or `[PAUSE 3 s]`. After a rehearsal, it can replay your own pace. |
| **Manual** | `1` | Arrow keys, a foot pedal or clicker (`PageUp` / `PageDown`), the trackpad, or clicking a word. |

You can switch at any time without losing your place. If voice tracking struggles on stage, press `2` and auto mode takes over from where you are.

## Writing your script

A script is a plain-text file:

```text
# Lines starting with # are ignored.

Hello everyone. One line in the file is one line on screen.
A blank line starts a new paragraph.

>>> CLICK 2 · Title of slide 2

[VIDEO — the demo plays]
[PAUSE 3 s]
Text after the video…
```

- **`>>> CLICK n · label`** is a slide change. It shows the orange marker telling you to move the deck to slide n, and it starts a new passage. The arrow keys `←` `→` jump between passages.
- **Lines in `[brackets]`** are stage directions. They are not spoken, and are hidden by default (Settings → Display shows them). Auto mode pauses on them:

  | Cue | Pause |
  |---|---|
  | `[VIDEO …]` | 7 s |
  | `[PAUSE 3 s]` or `[PAUSE 3–4 s]` | the time given (the average for a range) |
  | `[PAUSE]` | 1.5 s |
  | `[PERFORM …]` | 4 s |
  | `[APPLAUSE …]` | waits for Space |

  Every pause can be adjusted under Settings → Pauses.
- A whole line in `*italics*` is a stage direction too; a whole line in `**bold**` is shown normally. A line of `---` is ignored.

There are three ways to load a script:
- edit `script.txt` and reload the page;
- drag a `.txt` or `.md` file onto the window;
- paste or load it under Settings → Script.

A script you drop or paste is kept in the browser until you press **Default script** in the settings.

## On a real teleprompter or a second screen

1. In System Settings → Displays, set the teleprompter screen to **extend** the desktop, not mirror it.
2. Press **`D`**. A second window opens, already **mirrored** for teleprompter glass.
   - Drag it onto the teleprompter screen and press **`F`** for full screen. **`Esc`** leaves full screen; **`D`** closes the window.
   - **`M`** toggles the mirror, for example on a plain screen instead of glass.
3. The first window stays on your laptop as the control window, with the status bar and settings. The prompter window follows everything it does.

## Keyboard shortcuts

| Key | Action |
|---|---|
| `Space` | Pause / resume. During an automatic pause, continue now. In manual mode, start auto mode. |
| `1` `2` `3` | Manual / auto / voice mode. |
| `←` `→` | Previous / next passage (slide). |
| `↑` `↓` | Auto mode: faster / slower. Voice and manual modes: one line. |
| `⇧↑` `⇧↓` | Auto mode: change the speed of this passage only (remembered). |
| `PageUp` `PageDown` | Foot pedal or clicker: one line (or one passage, under Settings). |
| `Home` | Back to the start. |
| Click a word | Jump to that word, for example if voice tracking got lost. |
| Wheel / trackpad | Adjust the position. |
| `R` | Start / end a rehearsal. |
| `T` | Reset the timer. |
| `M` / `⇧M` | Horizontal / vertical mirror. |
| `+` (or `=`) `-` | Text size. |
| `F` | Full screen. |
| `D` | Open / close the display window for the prompter screen. |
| `H` | Hide / show the status bar. |
| `S` | Settings. `Esc` closes them. |
| `?` | Help. |

The status bar at the bottom shows the mode, the slide and the speed, the microphone level, what Whisper just heard, and a timer (in auto mode, the estimated end time). The thin orange line above it shows how far into the talk you are.

![Settings panel: display, speed per passage, pauses, voice and rehearsals](docs/settings.png)

## Tuning voice mode

Everything is under Settings → Voice.

- **Microphone.** Choose the right input. The built-in Mac microphone works from a couple of metres away. A lavalier microphone or the venue's sound desk is more reliable.
- **Speech threshold.** The green bar in the status bar should pass the orange mark when you speak and stay below it in silence. Otherwise Whisper "hears" noise.
- **Proper names.** Names Whisper may not know, comma-separated, such as product or company names. Do **not** paste your script here: given the script, Whisper starts inventing sentences.
- **Aliases.** If Whisper keeps writing a word differently, add a line like `gee one = g1` (heard = script word). Accents can cause this; "morning" may be heard as "money", for example.
- **Match strictness.** Higher means fewer false jumps but slightly more delay.
- **Test with an audio file.** Replays a recording as if it were the microphone, so you can check tracking without speaking. To make one from your script with a synthetic voice: `uv run python tools/make_demo_audio.py` (writes `rehearsals/demo/audio.wav`; `--skip 2` leaves out the 2nd sentence).

The **Browser** engine uses Chrome's own speech recognition, which sends audio to Google. Keep it as a fallback only.

**How well it works.** On a real 4-minute talk with the built-in microphone, Whisper recognised 94% of the words exactly. The text reached each word 0.3–0.4 s after it was spoken (median), and within 0.8 s for 9 words out of 10. Measurements under harder conditions (accents, noise, echo, a far microphone, a speaker who skips, improvises or restarts sentences) are in [docs/TESTING.md](docs/TESTING.md).

## Rehearsals: teach it your pace

1. Press **`R`**, ideally in voice mode, give the whole talk as you will on the day, then press **`R`** again.
2. The teleprompter measures your speed on each passage and the real length of each pause. Under Settings → Rehearsals you can apply them to auto mode.
3. Each rehearsal is saved in `rehearsals/<date_time>/`:
   - `mic-original.wav`: the microphone, untouched, at full quality;
   - `whisper-16k.wav`: exactly what Whisper heard (voice mode only);
   - `journal.json`: when each word was reached, and the settings used.

**Word-by-word rhythm (optional).** This builds `rhythm.json` from a rehearsal. On the next launch, auto mode replays your exact pace, breaths and pauses included:

```bash
uv run python tools/make_rhythm.py rehearsals/<date_time>/mic-original.wav --start 10 --end 270
```

`--start` and `--end` (in seconds) cut what was recorded before and after the talk. Settings → Auto → "Detailed rhythm" turns it off. If you change the script, run the tool again: the profile only applies to the exact same words.

## Privacy and security

- Everything runs on your computer. The server listens on `127.0.0.1` only, so other devices on the network cannot reach it.
- It only answers its own page. Other websites, other local servers and DNS tricks are refused, so a page you visit cannot read your rehearsals, change your settings or use the microphone.
- Your data stays in this folder (or in `--data-dir`): `settings.json`, `rhythm.json` and `rehearsals/`. Git ignores them.
- The only network access is the first download of the Python packages and of the Whisper model (from Hugging Face). Once the model is there, the server runs with `HF_HUB_OFFLINE=1`.

See [SECURITY.md](SECURITY.md) to report a vulnerability.

## Reliability

- Whisper runs in a separate process. If it hangs or crashes, it restarts within 3–4 s and the text finds its place again.
- The page opens right away. While Whisper loads (or downloads, on the first launch), the status bar says so.
- In voice mode, the text moves only when several words match. A jump forward needs more evidence than simply continuing, and the text never moves backwards on its own. If the voice is lost for more than 4 s, it searches further ahead with stricter matching.
- The display keeps scrolling when the control window is hidden, and the screen does not go to sleep.
- Only one control window is in charge at a time: if you open another, the old one goes idle.
- Tested for 20 minutes non-stop: no restart, no memory growth, no slowdown ([details](docs/TESTING.md#2-endurance)).
- **On the day, close heavy applications.** Whisper needs about 1.8 GB of memory. When a Mac runs short of memory, Whisper can stall for a few seconds. It is then restarted automatically, but the text lags behind meanwhile.

## More ways to run it

- From a terminal: `uv run --no-dev python server.py --open`. Options: `--port 8766`, and `--data-dir <folder>` to keep your script, settings and rehearsals elsewhere (it uses `script.txt` from that folder, or the sample if there is none).
- Without the server: open `teleprompter.html` directly in a browser. Auto and manual modes work; voice mode does not.
- **Other computers.** Local Whisper needs Apple Silicon, because it runs on [MLX](https://github.com/ml-explore/mlx). On Intel Macs, Linux or Windows the server still runs: auto and manual modes work, and voice mode can use the Browser engine (online).

## Troubleshooting

| Problem | What to check |
|---|---|
| It doesn't start. | Is uv installed (`uv --version`)? Is port 8766 busy (`lsof -iTCP:8766`)? The Terminal window shows what the server is doing. |
| Voice mode says "not available". | Local Whisper needs Apple Silicon (`uname -m` should print `arm64`). Use auto mode, or the Browser engine under Settings → Voice. |
| The text does not follow. | Watch the green microphone bar and what Whisper heard, in the status bar. Adjust the speech threshold. Add aliases for words it keeps getting wrong. |
| The first launch is slow. | It downloads about 1.6 GB (`mlx-community/whisper-large-v3-turbo`). Later launches are offline. |

## Files

| File | Purpose |
|---|---|
| `teleprompter.html` | The whole app: interface, voice alignment and auto mode. One file, no build step, no dependencies. |
| `server.py` | Local server: serves the page and `script.txt`, runs Whisper (MLX) and records rehearsals. |
| `Start Teleprompter.command` | The double-click launcher. |
| `script.txt` | Your talk (a sample to start with). |
| `tools/make_rhythm.py` | Builds `rhythm.json` from a rehearsal recording. |
| `tools/make_demo_audio.py` | Makes a test recording of your script with a synthetic voice (macOS). |
| `tests/` | The test suite; `tests/test_field.py` and `tests/field.py` are the field tests. |
| `docs/TESTING.md` | How it is tested, with the measured results. |
| `CLAUDE.md` | Architecture notes, written for AI coding assistants and readable by humans. |

## Development

```bash
uv sync                                  # Python packages, test tools included
uv run playwright install chromium       # the browser for the page tests (or have Google Chrome installed)
uv run pytest                            # all tests (≈ 1 min)
uv run ruff check . && uv run ruff format --check . && uv run mypy
npm ci && npx eslint .                   # lints the JavaScript inside teleprompter.html
```

The tests cover the server (HTTP, WebSockets, recordings, the local-only guard), the Whisper supervisor (real subprocesses that hang and crash on purpose), the rhythm tool, and the page itself in headless Chromium with a fake microphone: script parsing (checked word for word against the Python port on hundreds of random scripts), voice alignment (skipped sentences, repeats, improvisation, recovery), auto-mode timing, every keyboard shortcut, settings, the display window, and voice mode end to end. A fake recognizer stands in for Whisper, so they run on any machine. On an Apple Silicon Mac with the model downloaded, `TELEPROMPTER_WHISPER_TESTS=1 uv run pytest -m whisper` also runs the real Whisper. `TELEPROMPTER_FIELD_TESTS=1 uv run pytest -m field -s` runs the field tests and the endurance run (about 75 minutes): see [docs/TESTING.md](docs/TESTING.md).

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits and license

- [Whisper](https://github.com/openai/whisper) by OpenAI, run with [mlx-whisper](https://github.com/ml-explore/mlx-examples/tree/main/whisper) on Apple's [MLX](https://github.com/ml-explore/mlx); model weights from [mlx-community](https://huggingface.co/mlx-community/whisper-large-v3-turbo).
- Server: [aiohttp](https://github.com/aio-libs/aiohttp) and [NumPy](https://numpy.org/).

MIT License: see [LICENSE](LICENSE).
