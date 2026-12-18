"""tools/make_rhythm.py and tools/make_demo_audio.py (Whisper replaced by a fake)."""

from __future__ import annotations

import itertools
import json
import pathlib
import re
import shutil
import wave

import numpy as np
import pytest

import make_demo_audio
import make_rhythm as mr
import server

REPO = pathlib.Path(__file__).resolve().parent.parent
SAMPLE = (REPO / "script.txt").read_text(encoding="utf-8")


# ---------------------------------------------------------------- script words


def test_sample_script_words():
    w = mr.script_words(SAMPLE)
    assert w[:4] == ["Hello", "everyone,", "and", "thank"]
    assert w[-3:] == ["passage.", "Thank", "you."]
    assert len(w) == 87
    assert not any(x.startswith(("[", "#", ">>>")) for x in w)


@pytest.mark.parametrize(
    ("txt", "words"),
    [
        ("# comment\nHello world", ["Hello", "world"]),
        ("---\n----\n- not a rule", ["-", "not", "a", "rule"]),
        (">>> CLICK 2 · Title\n▶ CLICK 3\n>>> click → 4: label", []),
        (">>> CLICK\n>>> CLICK here", [">>>", "CLICK", ">>>", "CLICK", "here"]),  # no number: spoken text
        ("**Bold line**", ["Bold", "line"]),
        ("**>>> CLICK 5 · bold click**", []),
        ("*stage direction*\n[VIDEO]\n[PAUSE 3 s]", []),
        ("*a]b*", ["b]"]),  # becomes "[a]b]": an inline cue, then "b]"
        ("Before [laugh] after [PAUSE] end", ["Before", "after", "end"]),
        ("  indented\t words  ", ["indented", "words"]),
        ("win\r\nlines\r\n", ["win", "lines"]),
        ("old\rmac", ["oldmac"]),  # the page drops \r: same here
        ("﻿Hello", ["Hello"]),
        ("a b c", ["a", "b", "c"]),  # JavaScript spaces
        ("x\x1cy", ["x\x1cy"]),  # Python whitespace, not JavaScript's
        ("[open bracket", ["[open", "bracket"]),
        ("", []),
    ],
)
def test_script_words_cases(txt, words):
    assert mr.script_words(txt) == words


def test_read_script_like_a_browser(tmp_path):
    p = tmp_path / "s.txt"
    p.write_bytes(b"\xef\xbb\xbf# c\r\nOne two\rthree \xff\n")
    txt = mr.read_script(p)
    assert txt.startswith("# c\r\n")
    assert mr.script_words(txt) == ["One", "twothree", "�"]


def test_default_script_matches_script_txt():
    """The page embeds a copy of script.txt, used when it is opened without the server."""
    html = (REPO / "teleprompter.html").read_text(encoding="utf-8")
    m = re.search(r'<script id="default-script" type="text/plain">(.*?)</script>', html, re.S)
    assert m
    assert m.group(1) == SAMPLE


def test_versions_agree():
    html = (REPO / "teleprompter.html").read_text(encoding="utf-8")
    toml = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert f"const VERSION = '{server.__version__}';" in html
    assert f'version = "{server.__version__}"' in toml
    assert f"## [{server.__version__}]" in (REPO / "CHANGELOG.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- alignment


def heard_from(words, t0=1.0, step=0.4):
    return [(" " + w, t0 + i * step, t0 + i * step + 0.3) for i, w in enumerate(words)]


def test_align_perfect():
    words = mr.script_words(SAMPLE)
    s, e, found = mr.align(words, heard_from(words))
    assert found == len(words)
    assert s[0] == 0
    assert s[1] == pytest.approx(0.4)
    assert all(b > a for a, b in itertools.pairwise(s))
    assert all(y >= x + 0.08 - 1e-9 for x, y in zip(s, e, strict=True))


def test_align_interpolates_missing_words():
    words = ["one", "two", "three", "four", "five"]
    heard = [(" One", 0.0, 0.2), (" two,", 0.5, 0.7), (" five.", 2.0, 2.3)]
    s, e, found = mr.align(words, heard)
    assert found == 3
    assert s == [0.0, 0.5, 1.0, 1.5, 2.0]
    assert e[2] == pytest.approx(1.233, abs=1e-3)


def test_align_ignores_punctuation_and_extra_words():
    words = ["Hello", "—", "world", "…"]
    heard = [(" uh", 0.0, 0.1), (" hello", 1.0, 1.2), (" -", 1.3, 1.3), (" big", 1.4, 1.5), (" world", 2.0, 2.4)]
    s, _, found = mr.align(words, heard)
    assert found == 2
    assert s == [0.0, 0.5, 1.0, 1.0]


@pytest.mark.parametrize("heard", [[], [(" banana", 0.0, 1.0)], [(" hello", 0.0, 1.0)]])
def test_align_needs_evidence(heard):
    with pytest.raises(ValueError, match="matched"):
        mr.align(["hello", "world"], heard)


def test_align_empty_script():
    with pytest.raises(ValueError, match="no words"):
        mr.align([], [(" hi", 0, 1)])


# ---------------------------------------------------------------- audio


def test_resample_keeps_pitch():
    rate = 48000
    t = np.arange(rate) / rate
    a = np.sin(2 * np.pi * 440 * t)
    b = mr.resample(a, rate)
    assert len(b) == 16000
    assert b.dtype == np.float32
    assert np.argmax(np.abs(np.fft.rfft(b))) == 440
    assert mr.resample(np.zeros(0), rate).size == 0


@pytest.mark.parametrize("width", [2, 3, 4])
def test_read_wav(tmp_path, width):
    rate, a = 22050, np.linspace(-0.9, 0.9, 1000)
    scale = {2: 32767, 3: 8388607, 4: 2147483647}[width]
    i = np.round(a * scale).astype(np.int64)
    raw = b"".join(int(x).to_bytes(width, "little", signed=True) for x in np.repeat(i, 2))
    p = tmp_path / "x.wav"
    with wave.open(str(p), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(raw)
    back, r = mr.read_wav(p)
    assert r == rate
    assert np.abs(back - a).max() < 1e-4


def test_read_wav_from_server_recorder(tmp_path):
    rec = server.Recorder(tmp_path, "r", "mic-original", 48000, 2, 3)
    t = np.arange(4800) / 48000
    rec.write(np.repeat(0.5 * np.sin(2 * np.pi * 100 * t), 2).astype(np.float32))
    rec.close()
    a = mr.load_audio(rec.path)
    assert len(a) == 1600
    assert np.abs(a).max() == pytest.approx(0.5, abs=0.02)


def test_load_audio_needs_a_converter(tmp_path, monkeypatch):
    p = tmp_path / "talk.m4a"
    p.write_bytes(b"not a wav")
    monkeypatch.setattr(mr.shutil, "which", lambda name: None)
    with pytest.raises(SystemExit, match="ffmpeg"):
        mr.load_audio(p)


# ---------------------------------------------------------------- command line


def fake_transcriber(words, start=0.5, step=0.35):
    calls = []

    def transcribe(audio, glossary):
        calls.append((len(audio), glossary))
        return heard_from(words, start, step)

    transcribe.calls = calls
    return transcribe


def test_main_writes_rhythm(tmp_path, capsys):
    folder = tmp_path / "rehearsals" / "2026-12-11_101010"
    folder.mkdir(parents=True)
    rec = server.Recorder(tmp_path / "rehearsals", "2026-12-11_101010")
    rec.write(np.zeros(16000 * 5, np.float32))
    rec.close()
    script = tmp_path / "script.txt"
    script.write_text(SAMPLE, encoding="utf-8")
    words = mr.script_words(SAMPLE)
    tr = fake_transcriber(words)
    out = tmp_path / "rhythm.json"
    argv = [str(rec.path), "--script", str(script), "--out", str(out), "--start", "1", "--end", "4"]
    mr.main([*argv, "--glossary", "Acme"], transcriber=tr)
    assert tr.calls == [(48000, "Acme")]
    j = json.loads(out.read_text(encoding="utf-8"))
    assert j["id"] == "2026-12-11_101010"
    assert j["label"] == "Rehearsal 2026-12-11_101010"
    assert len(j["s"]) == len(j["e"]) == len(words)
    assert "87/87 script words matched (100 %)" in capsys.readouterr().out


def test_main_errors(tmp_path):
    wav = tmp_path / "a.wav"
    rec = server.Recorder(tmp_path, "x")
    rec.write(np.zeros(16000 * 2, np.float32))
    rec.close()
    shutil.move(rec.path, wav)
    script = tmp_path / "s.txt"
    script.write_text("Hello there friend", encoding="utf-8")
    with pytest.raises(SystemExit, match="Less than a second"):
        mr.main([str(wav), "--script", str(script), "--start", "1.5"], transcriber=fake_transcriber([]))
    argv = [str(wav), "--script", str(script), "--out", str(tmp_path / "r.json")]
    with pytest.raises(SystemExit, match="matched"):
        mr.main(argv, transcriber=fake_transcriber(["no"]))
    script.write_text("# only a comment\n[VIDEO]", encoding="utf-8")
    with pytest.raises(SystemExit, match="no spoken words"):
        mr.main([str(wav), "--script", str(script)], transcriber=fake_transcriber([]))


# ---------------------------------------------------------------- demo audio


def test_say_text():
    txt = make_demo_audio.say_text(SAMPLE)
    lines = txt.splitlines()
    assert lines[0] == "Hello everyone, and thank you for being here."
    assert "[[slnc 3000]]" in lines  # [VIDEO …]
    assert lines.count("[[slnc 400]]") == 4  # four slide changes
    assert "[[slnc 3000]]" in lines[lines.index("[[slnc 3000]]") + 1 :]  # [PAUSE 3 s]
    assert "VIDEO" not in txt
    skipped = make_demo_audio.say_text(SAMPLE, skip=1)
    assert "Hello everyone" not in skipped
    assert "This is a sample text" in skipped
    assert make_demo_audio.say_text("Wow a[[b now") == "Wow a[b now\n"  # no `say` commands


@pytest.mark.skipif(not (shutil.which("say") and shutil.which("afconvert")), reason="macOS only")
def test_make_demo_audio(tmp_path):
    script = tmp_path / "s.txt"
    script.write_text("Hello world.\n[PAUSE 1 s]\nGoodbye.", encoding="utf-8")
    out = tmp_path / "demo" / "audio.wav"
    make_demo_audio.main(["--script", str(script), "--out", str(out), "--voice", "No Such Voice"])
    with wave.open(str(out)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, 16000)
        assert w.getnframes() / 16000 > 1.5  # the words, and the one-second pause
