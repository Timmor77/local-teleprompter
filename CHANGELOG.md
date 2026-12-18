# Changelog

All notable changes to this project are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-18

First public release. The teleprompter was used on stage for a TED-style talk; this release prepares it for everyone.

### Added
- Voice mode with local Whisper (MLX, Apple Silicon), auto mode with speeds per passage and pauses per cue, manual mode.
- Display window for a teleprompter screen or glass (mirrored), driven by the control window.
- Rehearsals: recording of the microphone, measured speed per passage and pause lengths; `tools/make_rhythm.py` for a word-by-word rhythm.
- `tools/make_demo_audio.py`: a test recording of your script, read by a synthetic voice (macOS).
- Drag a `.txt` or `.md` file onto the window to load it as the script.
- A thin progress line above the status bar shows how far into the talk you are.
- `--data-dir` to keep your script, settings and rehearsals outside the program folder.
- A test suite (server, Whisper supervisor, tools, and the page in headless Chromium), linting (Ruff, mypy, ESLint) and continuous integration on macOS and Linux.

### Changed
- The page opens right away; Whisper loads (or downloads) in the background, and the status bar says so.
- On computers without Apple Silicon the server still runs (auto and manual modes, browser speech engine) and says that local Whisper is not available.
- `tools/make_rhythm.py` reads the script exactly as the page does (it used to differ on `>>> CLICK` lines without a number, `*…]…*` lines, byte order marks and old Mac line endings), reads WAV files without external tools, and ignores punctuation-only words when matching.

### Security
- The server only answers its own page: requests from other websites, other local servers or rebound host names are refused (`Host`, `Origin` and `Sec-Fetch-Site` checks), including the microphone WebSockets.
- Settings read from `settings.json`, the browser or an imported file are type-checked before use, so a bad file cannot inject HTML into the settings panel.
- Malformed audio frames and control messages are ignored instead of closing the connection.

[1.0.0]: https://github.com/Timmor77/local-teleprompter/releases/tag/v1.0.0
