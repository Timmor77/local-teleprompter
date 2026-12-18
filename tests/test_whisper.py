"""The real thing: Whisper (MLX) listening to a synthetic reading of the sample script.

Needs an Apple Silicon Mac, the model downloaded (start the teleprompter once), and macOS `say`.
Run with:  TELEPROMPTER_WHISPER_TESTS=1 uv run pytest -m whisper
"""

from __future__ import annotations

import itertools
import os
import shutil
import time

import pytest

import make_demo_audio
import make_rhythm as mr
import server
from conftest import REPO

pytestmark = [
    pytest.mark.whisper,
    pytest.mark.skipif(os.environ.get("TELEPROMPTER_WHISPER_TESTS") != "1", reason="set TELEPROMPTER_WHISPER_TESTS=1"),
    pytest.mark.skipif(not server.whisper_available(), reason="needs mlx-whisper (Apple Silicon)"),
    pytest.mark.skipif(not server.model_cached(), reason="Whisper model not downloaded yet"),
    pytest.mark.skipif(not shutil.which("say"), reason="needs macOS `say`"),
]

SCRIPT = REPO / "script.txt"
WORDS = mr.script_words(mr.read_script(SCRIPT))
N = len(WORDS)


@pytest.fixture(scope="module")
def offline():
    old = os.environ.get("HF_HUB_OFFLINE")
    os.environ["HF_HUB_OFFLINE"] = "1"  # as the server does: never touch the network
    yield
    if old is None:
        os.environ.pop("HF_HUB_OFFLINE", None)
    else:
        os.environ["HF_HUB_OFFLINE"] = old


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    d = tmp_path_factory.mktemp("demo")
    make_demo_audio.main(["--script", str(SCRIPT), "--out", str(d / "full.wav")])
    make_demo_audio.main(["--script", str(SCRIPT), "--out", str(d / "skip.wav"), "--skip", "2"])
    return d


def test_transcribe(demo, offline):
    audio = mr.load_audio(demo / "full.wav")
    text = server.transcribe(audio[: 5 * 16000], "").lower()
    assert "hello everyone" in text


def test_make_rhythm_with_whisper(demo, offline, tmp_path, capsys):
    out = tmp_path / "rhythm.json"
    r = mr.main([str(demo / "full.wav"), "--script", str(SCRIPT), "--out", str(out)])
    assert len(r["s"]) == N
    matched = int(capsys.readouterr().out.split("/")[0])
    assert matched >= 0.9 * N
    assert r["s"] == sorted(r["s"])


def reach_end(pages_factory, live, audio, timeout: float = 180) -> tuple[int, list[int]]:
    """Voice mode in Chrome, the microphone being `audio`: how far the text gets, through which words."""
    dec = server.Decoder()
    srv = live(dec)
    t0 = time.monotonic()
    while not dec.ready:
        assert time.monotonic() - t0 < 120, "Whisper did not load"
        time.sleep(0.2)
    page = pages_factory(audio).open(srv.url)
    page.keyboard.press("3")
    page.wait_for_function("st.voiceOk")
    page.evaluate("window.reached = []; setInterval(() => reached[st.voiceWord] ??= performance.now(), 20)")
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if page.evaluate("st.voiceWord") >= N - 1:
            break
        time.sleep(0.25)
    return page.evaluate("st.voiceWord"), page.evaluate("reached.flatMap((t, i) => t == null ? [] : [i])")


@pytest.fixture
def pages_factory(live):
    from playwright.sync_api import sync_playwright

    from test_page import Pages, launch

    pw = sync_playwright().start()
    opened = []

    def make(audio):
        p = Pages(launch(pw, audio))
        opened.append(p)
        return p

    yield make
    for p in opened:
        p.close()
        p.browser.close()
    pw.stop()
    for p in opened:
        assert p.errors == []


def test_voice_mode_follows_a_reading(pages_factory, live, demo, offline):
    last, seen = reach_end(pages_factory, live, demo / "full.wav")
    assert last == N - 1
    steps = [b - a for a, b in itertools.pairwise(seen)]
    assert max(steps) <= 6  # a steady reading: the text moves a few words at a time, never leaps


def test_voice_mode_catches_up_after_a_skipped_sentence(pages_factory, live, demo, offline):
    last, _ = reach_end(pages_factory, live, demo / "skip.wav")
    assert last == N - 1
