# Contributing

Thank you for helping. Bug reports, ideas and pull requests are all welcome.

## Reporting a problem

Open an issue with:
- what you did, what you expected, and what happened;
- your Mac (chip and macOS version) and browser;
- the Terminal output of the server, if it is about voice mode or recordings.

Please do not attach rehearsal recordings or your script unless you are happy for them to be public.

## Making a change

The project is deliberately small: one HTML file with no build step and no dependencies, and one Python server. Please keep it that way: a change that needs a bundler or a framework is unlikely to be merged.

```bash
uv sync                               # Python packages and test tools
uv run playwright install chromium    # browser for the page tests (or have Google Chrome installed)
npm ci                                # ESLint, for the JavaScript in teleprompter.html
```

Before opening a pull request:

```bash
uv run pytest                         # all tests
uv run ruff check . && uv run ruff format --check . && uv run mypy
npx eslint .
```

If you have an Apple Silicon Mac with the Whisper model downloaded, also run the real-Whisper tests:

```bash
TELEPROMPTER_WHISPER_TESTS=1 uv run pytest -m whisper
```

Some things to keep in mind:
- **Script parsing exists twice**: `parse()` and `build()` in `teleprompter.html`, and `script_words()` in `tools/make_rhythm.py`. They must give exactly the same words. `tests/test_page.py::test_same_words_as_python` checks this on hundreds of random scripts.
- **The sample script exists twice**: `script.txt` and the `default-script` block in `teleprompter.html`. A test checks they are identical.
- **The version** is in `pyproject.toml`, `server.py` (`__version__`), `teleprompter.html` (`VERSION`) and `CHANGELOG.md`. A test checks they agree.
- New keyboard shortcuts go in the help overlay in `teleprompter.html` and in the README table (a test checks the README).
- `CLAUDE.md` describes the architecture; update it when you change how things fit together.

## Code of conduct

Be kind and assume good faith. Harassment or personal attacks are not tolerated.
