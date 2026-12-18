"""Build rhythm.json (word-by-word timing for auto mode) from a rehearsal recording.

Usage (from the teleprompter folder):
    uv run python tools/make_rhythm.py rehearsals/<date_time>/mic-original.wav
    uv run python tools/make_rhythm.py rehearsals/<id>/whisper-16k.wav --start 12.5 --end 260 --label "Monday"

It transcribes the recording with Whisper (word timestamps), aligns the heard words to the words
of script.txt, and writes rhythm.json next to server.py. Script words Whisper missed get times
interpolated from their neighbours. On the next launch, the teleprompter applies the new rhythm
once (auto mode then replays your own pace, breaths and pauses included).

--start / --end (seconds) cut away chat before and after the talk.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import wave

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODEL = os.environ.get("TELEPROMPTER_MODEL", "mlx-community/whisper-large-v3-turbo")
SR = 16000

# ---------------------------------------------------------------- script words
# An exact port of parse() and build() in teleprompter.html, so that word n here is word n there.
# JavaScript semantics are spelled out: its \s, trim() and "." differ from Python's.
_JS_WS = "\t\n\x0b\x0c\r    -     　﻿"
_WS = f"[{_JS_WS}]"
_DOT = "[^\n\r  ]"  # JavaScript "." (no s flag)
_RE_TRIM = re.compile(rf"\A{_WS}+|{_WS}+\Z")
_RE_RULE = re.compile(r"-{3,}")
_RE_BOLD = re.compile(rf"\A\*\*({_DOT}*)\*\*\Z")
_RE_CLICK = re.compile(
    rf"\A(?:>>>|▶){_WS}*[Cc][Ll][Ii][Cc][Kk]{_WS}*(?:→{_WS}*)?([0-9]+){_WS}*[·:—-]?{_WS}*({_DOT}*)\Z"
)
_RE_ITALIC = re.compile(rf"\A\*({_DOT}+)\*\Z")
_RE_CUE_LINE = re.compile(r"\[[^\]]*\]")
_RE_CUE_SPLIT = re.compile(r"(\[[^\]]*\])")
_RE_CUE_PART = re.compile(rf"\[{_DOT}*\]")
_RE_SPACES = re.compile(f"{_WS}+")


def js_trim(s: str) -> str:
    return _RE_TRIM.sub("", s)


def script_lines(txt: str):
    """(kind, line) for every meaningful line: kind is "click", "cue" or "text"."""
    for raw in txt.replace("\r", "").split("\n"):
        line = js_trim(raw)
        if not line or _RE_RULE.fullmatch(line) or line.startswith("#"):
            continue
        line = _RE_BOLD.sub(r"\1", line, count=1)
        if _RE_CLICK.match(line):
            yield "click", line
            continue
        m = _RE_ITALIC.match(line)
        if m:
            line = "[" + m.group(1) + "]"
        yield ("cue" if _RE_CUE_LINE.fullmatch(line) else "text"), line


def spoken_parts(line: str) -> list[str]:
    """The pieces of a text line that are spoken (inline [cues] removed)."""
    return [p for p in _RE_CUE_SPLIT.split(line) if js_trim(p) and not _RE_CUE_PART.fullmatch(p)]


def script_words(txt: str) -> list[str]:
    """Same word list as teleprompter.html (WORDS): spoken words only, in order."""
    words: list[str] = []
    for kind, line in script_lines(txt):
        if kind == "text":
            for part in spoken_parts(line):
                words += [w for w in _RE_SPACES.split(part) if w]
    return words


def read_script(path: pathlib.Path) -> str:
    """As the browser reads it: UTF-8, leading byte order mark dropped, line endings untouched."""
    return path.read_bytes().decode("utf-8-sig", errors="replace")


# ---------------------------------------------------------------- alignment


def norm(w: str) -> str:
    w = w.lower().replace("’", "'")
    return re.sub(r"[^a-z0-9]", "", w)


def align(words: list[str], heard: list[tuple[str, float, float]]) -> tuple[list[float], list[float], int]:
    """Start and end time of every script word (seconds, from the first word).

    heard: (word, start, end) as Whisper heard them. Script words that were not heard get times
    interpolated from their neighbours. Returns (starts, ends, number of words matched)."""
    if not words:
        raise ValueError("The script has no words.")
    # punctuation-only words ("—", "…") take no part in the matching: they are interpolated
    si = [i for i, w in enumerate(words) if norm(w)]
    hi = [j for j, h in enumerate(heard) if norm(h[0])]
    sa, ha = [norm(words[i]) for i in si], [norm(heard[j][0]) for j in hi]
    times: dict[int, tuple[float, float]] = {}  # script word → (start, end)
    for blk in difflib.SequenceMatcher(None, sa, ha, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            _, t0, t1 = heard[hi[blk.b + k]]
            times[si[blk.a + k]] = (float(t0), float(t1))
    known = sorted(times)
    if len(known) < 2:
        raise ValueError("Almost nothing matched the script: wrong file, or wrong --start/--end?")
    xs = np.arange(len(words))
    s_arr = np.interp(xs, known, [times[i][0] for i in known])
    e_arr = np.maximum(np.interp(xs, known, [times[i][1] for i in known]), s_arr + 0.08)
    t0 = s_arr[0]
    return [round(float(x - t0), 3) for x in s_arr], [round(float(x - t0), 3) for x in e_arr], len(known)


# ---------------------------------------------------------------- audio


def resample(a: np.ndarray, rate: int, to: int = SR) -> np.ndarray:
    """Band-limited resampling (FFT), good enough for speech recognition."""
    if rate == to or len(a) == 0:
        return a.astype(np.float32)
    n = max(1, round(len(a) * to / rate))
    spec = np.fft.rfft(a.astype(np.float64))
    out = np.fft.irfft(spec[: n // 2 + 1], n) * (n / len(a))
    return out.astype(np.float32)


def read_wav(path: pathlib.Path) -> tuple[np.ndarray, int]:
    """PCM WAV (16, 24 or 32-bit) → mono float32, and its sample rate."""
    with wave.open(str(path)) as w:
        ch, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
        raw = w.readframes(w.getnframes())
    if width == 2:
        a = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif width == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        i = b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16)
        a = (np.where(i >= 1 << 23, i - (1 << 24), i)).astype(np.float32) / 8388608
    elif width == 4:
        a = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648
    else:
        raise wave.Error(f"unsupported sample width: {width * 8} bits")
    return a.reshape(-1, ch).mean(axis=1), rate


def load_audio(path: pathlib.Path) -> np.ndarray:
    """Any audio file → mono 16 kHz float32. WAV is read directly; other formats need
    afconvert (macOS) or ffmpeg."""
    try:
        a, rate = read_wav(path)
        return resample(a, rate)
    except (wave.Error, EOFError):
        pass
    with tempfile.TemporaryDirectory() as d:
        out = pathlib.Path(d) / "a.wav"
        if shutil.which("afconvert"):
            cmd = ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(path), str(out)]
        elif shutil.which("ffmpeg"):
            cmd = ["ffmpeg", "-loglevel", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), str(out)]
        else:
            raise SystemExit(f"Cannot read {path.name}: convert it to WAV, or install ffmpeg.")
        subprocess.run(cmd, check=True)
        a, rate = read_wav(out)
        return resample(a, rate)


def transcribe_words(audio: np.ndarray, glossary: str, model: str = MODEL) -> list[tuple[str, float, float]]:
    import mlx_whisper

    r = mlx_whisper.transcribe(
        audio,
        path_or_hf_repo=model,
        language="en",
        word_timestamps=True,
        initial_prompt=glossary or None,
        condition_on_previous_text=False,
        verbose=None,
    )
    return [(w["word"], w["start"], w["end"]) for s in r["segments"] for w in s.get("words", [])]


# ---------------------------------------------------------------- command line


def main(argv: list[str] | None = None, transcriber=transcribe_words) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("audio", type=pathlib.Path)
    ap.add_argument("--start", type=float, default=0.0, help="seconds to skip at the start")
    ap.add_argument("--end", type=float, default=None, help="where the talk ends, in seconds")
    ap.add_argument("--label", default=None, help="name shown in the settings")
    ap.add_argument("--glossary", default="", help="proper names, e.g. 'Acme, Kubernetes'")
    ap.add_argument("--script", type=pathlib.Path, default=ROOT / "script.txt")
    ap.add_argument("--out", type=pathlib.Path, default=ROOT / "rhythm.json")
    a = ap.parse_args(argv)

    words = script_words(read_script(a.script))
    if not words:
        raise SystemExit(f"{a.script} has no spoken words.")
    audio = load_audio(a.audio)
    i0 = max(0, int(a.start * SR))
    i1 = len(audio) if a.end is None else min(len(audio), int(a.end * SR))
    if i1 - i0 < SR:
        raise SystemExit("Less than a second of audio between --start and --end.")
    heard = transcriber(audio[i0:i1], a.glossary)
    try:
        s, e, found = align(words, heard)
    except ValueError as err:
        raise SystemExit(str(err)) from None

    rid = a.audio.resolve().parent.name or "rehearsal"
    out = {"id": rid, "label": a.label or f"Rehearsal {rid}", "s": s, "e": e}
    a.out.write_text(json.dumps(out), encoding="utf-8")
    dur = e[-1] - s[0]
    print(
        f"{found}/{len(words)} script words matched ({100 * found / len(words):.0f} %). "
        f"Talk: {dur // 60:.0f} min {dur % 60:02.0f} s, {len(words) / dur * 60:.0f} words/min."
    )
    print(f"Wrote {a.out}. Restart the teleprompter to apply it.")
    return out


if __name__ == "__main__":
    main()
