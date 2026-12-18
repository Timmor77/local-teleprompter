"""Field-test helpers: realistic recordings of a talk, with the exact time of every word.

A recording is built line by line with macOS `say`, so we know where each line starts. Inside a
line, Whisper's word timestamps (on that clean line alone) give the time of each word. Variants
reuse the same line recordings: accents, speaking rates, background noise, a reverberant room,
a quiet microphone, skipped sentences, improvised sentences, false starts and long silences.

Every recording starts with a short beep at FILE_BEEP seconds: the page finds it in the audio it
captures, which ties the browser's audio clock to the file's clock without any drift.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import pathlib
import re
import subprocess
import tempfile

import numpy as np

import make_rhythm as mr

SR = 16000
FILE_BEEP = 1.0  # seconds: start of the sync beep in every recording
TALK = pathlib.Path(__file__).resolve().parent / "data" / "field_talk.txt"

IMPROVISED = [
    "Actually, let me tell you something I didn't plan to say tonight, about my old blue bicycle.",
    "Sorry, I lost my train of thought for a second there, where was I?",
]
BABBLE_TEXT = (
    "The meeting has been moved to the second floor, so please bring your own coffee and the printed agenda. "
    "Did anyone see where the keys went? I left them right next to the window this morning. "
    "We should probably order more chairs before the conference starts on Friday afternoon."
)


@dataclasses.dataclass
class Line:
    kind: str  # "text", "click" or "cue"
    text: str
    words: list[str]  # spoken words, as the page counts them
    first: int  # index of its first word in the whole script


def talk_lines(txt: str) -> list[Line]:
    out, n = [], 0
    for kind, line in mr.script_lines(txt):
        words = mr.script_words(line) if kind == "text" else []
        out.append(Line(kind, line, words, n))
        n += len(words)
    return out


def cue_seconds(line: str) -> float:
    """How long the reader stays silent on a cue line (a video is played on stage)."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*s\b", line, re.I)
    if m:
        return float(m.group(1).replace(",", "."))
    if "VIDEO" in line.upper():
        return 8.0
    return 1.5


def _say(text: str, voice: str, rate: int, cache: pathlib.Path) -> np.ndarray:
    key = re.sub(r"[^A-Za-z0-9]+", "_", f"{voice}_{rate}_{hashlib.sha1(text.encode()).hexdigest()[:12]}")
    wav = cache / f"{key}.wav"
    if not wav.exists():
        with tempfile.TemporaryDirectory() as d:
            aiff = pathlib.Path(d) / "a.aiff"
            subprocess.run(["say", "-v", voice, "-r", str(rate), "-o", str(aiff), text], check=True)
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(wav)], check=True)
    a, rate_ = mr.read_wav(wav)
    return _trim(mr.resample(a, rate_))


def _trim(a: np.ndarray, thr: float = 0.01) -> np.ndarray:
    idx = np.flatnonzero(np.abs(a) > thr)
    if not len(idx):
        return a[:0]
    return a[max(0, idx[0] - 80) : idx[-1] + 160]


@functools.cache
def _line_times(key: tuple[str, ...], audio_bytes: bytes) -> tuple[list[float], list[float]]:
    """Word start and end times inside one clean line (seconds from the line's start)."""
    words = list(key)
    audio = np.frombuffer(audio_bytes, np.float32)
    heard = mr.transcribe_words(np.concatenate([audio, np.zeros(SR // 2, np.float32)]), "")
    s, e, _ = mr.align(words, heard)
    first = next((h[1] for h in heard if mr.norm(h[0])), 0.0)
    off = min(max(first, 0.0), 0.3)  # the trimmed clip starts with the first word
    return [x + off for x in s], [x + off for x in e]


def _words_in(clip: np.ndarray, words: list[str]) -> int:
    """How many of the line's first words a cut-off recording contains."""
    heard = [mr.norm(h[0]) for h in mr.transcribe_words(np.concatenate([clip, np.zeros(SR // 2, np.float32)]), "")]
    heard = [h for h in heard if h]
    k = 0
    for w in words:
        if k < len(heard) and mr.norm(w) == heard[k]:
            k += 1
        else:
            break
    return k


def release_model() -> None:
    """Frees the copy of Whisper used here for the reference timings: during a measurement, only
    the server's Whisper process should hold the model, as in real use."""
    import gc
    import sys

    mod = sys.modules.get("mlx_whisper.transcribe")
    if mod is not None and hasattr(mod, "ModelHolder"):
        mod.ModelHolder.model = None
        mod.ModelHolder.model_path = None
    gc.collect()
    try:
        import mlx.core as mx

        mx.clear_cache()
    except (ImportError, AttributeError):
        pass


def system_memory() -> dict:
    """The Mac's memory state: free share and swap in use (to explain a slowdown, if any)."""
    import subprocess as sp

    out = {}
    swap = sp.run(["sysctl", "-n", "vm.swapusage"], capture_output=True, text=True, check=False).stdout
    m = re.search(r"used = ([\d.]+)M", swap)
    if m:
        out["swap_used_mb"] = round(float(m.group(1)))
    mp = sp.run(["memory_pressure"], capture_output=True, text=True, check=False).stdout
    m = re.search(r"free percentage: (\d+)%", mp)
    if m:
        out["free_pct"] = int(m.group(1))
    return out


def spoken_for_say(line: str) -> str:
    return " ".join(p.strip() for p in mr.spoken_parts(line)).replace("[[", "[")


@dataclasses.dataclass
class Recording:
    audio: np.ndarray
    starts: dict[int, float]  # script word → start time in the file (seconds); missing = not spoken
    ends: dict[int, float]
    n_words: int
    silences: list[tuple[float, float]]  # long silences (> 3 s) in the file

    def save(self, path: pathlib.Path) -> pathlib.Path:
        import wave

        a = np.clip(self.audio, -1, 1)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes((a * 32767).astype("<i2").tobytes())
        return path

    @property
    def seconds(self) -> float:
        return len(self.audio) / SR


def build(
    cache: pathlib.Path,
    voice: str = "Samantha",
    rate: int = 170,
    *,
    skip_lines: tuple[int, ...] = (),
    improvise_after: tuple[int, ...] = (),
    false_start: tuple[int, ...] = (),
    extra_silence_after: dict[int, float] | None = None,
    video_seconds: float | None = None,
    txt: str | None = None,
) -> Recording:
    """The talk as one recording. Line numbers count text lines only, from 1."""
    lines = talk_lines(txt if txt is not None else mr.read_script(TALK))
    sil = lambda s: np.zeros(int(s * SR), np.float32)  # noqa: E731
    t = np.arange(int(0.25 * SR)) / SR
    beep = (0.5 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)
    parts: list[np.ndarray] = [sil(FILE_BEEP), beep, sil(1.5)]
    pos = FILE_BEEP + 0.25 + 1.5
    starts: dict[int, float] = {}
    ends: dict[int, float] = {}
    silences: list[tuple[float, float]] = []
    n_text = 0
    extra = extra_silence_after or {}

    def add(a: np.ndarray) -> None:
        nonlocal pos
        parts.append(a)
        pos += len(a) / SR

    def pause(s: float) -> None:
        if s > 3:
            silences.append((pos, pos + s))
        add(sil(s))

    for ln in lines:
        if ln.kind == "click":
            pause(0.6)
        elif ln.kind == "cue":
            s = cue_seconds(ln.text)
            if "VIDEO" in ln.text.upper() and video_seconds is not None:
                s = video_seconds
            pause(s)
        else:
            n_text += 1
            if n_text in skip_lines:
                continue
            clip = _say(spoken_for_say(ln.text), voice, rate, cache)
            said_first: dict[int, tuple[float, float]] = {}
            if n_text in false_start:  # starts the sentence, stops, starts again
                half = _trim(clip[: len(clip) * 2 // 5])
                # the words of the false start were said then: that is when the text may reach them
                k = _words_in(half, ln.words)
                if k >= 2:
                    hs, he = _line_times(tuple(ln.words[:k]), half.astype(np.float32).tobytes())
                    # every word Whisper recognised in the false start counts as said then, even the
                    # last one, cut off: the teleprompter hears it too
                    said_first = {i: (pos + hs[i], pos + he[i]) for i in range(k)}
                add(half)
                pause(0.5)
            s, e = _line_times(tuple(ln.words), clip.astype(np.float32).tobytes())
            for k in range(len(ln.words)):
                starts[ln.first + k], ends[ln.first + k] = said_first.get(k, (pos + s[k], pos + e[k]))
            add(clip)
            pause(0.35)
            if n_text in improvise_after:
                for sentence in IMPROVISED[: 1 + (n_text % 2)]:
                    add(_say(sentence, voice, rate, cache))
                    pause(0.4)
            if n_text in extra:
                pause(extra[n_text])
    pause(6.0)
    n_words = sum(len(ln.words) for ln in lines)
    return Recording(np.concatenate(parts), starts, ends, n_words, silences)


# ---------------------------------------------------------------- acoustic conditions


def _rms(a: np.ndarray) -> float:
    return float(np.sqrt(np.mean(a.astype(np.float64) ** 2)) + 1e-12)


def babble(cache: pathlib.Path, seconds: float, seed: int = 0) -> np.ndarray:
    """Background chatter: several voices talking at once, reversed so that no words can be
    recognised (a standard way to make speech-like noise), plus some broadband room noise."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    out = np.zeros(n, np.float32)
    for voice in ("Daniel", "Karen", "Fred", "Moira", "Rishi"):
        clip = _say(BABBLE_TEXT, voice, 190, cache)[::-1]
        reps = np.tile(clip, n // len(clip) + 2)
        start = int(rng.integers(0, len(clip)))
        out += reps[start : start + n] / _rms(clip)
    pink = np.cumsum(rng.normal(size=n)).astype(np.float32)
    pink -= np.convolve(pink, np.ones(400) / 400, mode="same")  # crude pink-ish noise, no DC drift
    out = out / _rms(out) + 0.5 * pink / _rms(pink)
    return out / _rms(out)


def add_noise(rec: Recording, noise: np.ndarray, snr_db: float) -> Recording:
    """Mixes noise at a given signal-to-noise ratio (speech level measured on the speech only),
    from just after the sync beep to the end."""
    a = rec.audio.copy()
    begin = int((FILE_BEEP + 0.5) * SR)
    speech = np.concatenate([a[int(rec.starts[i] * SR) : int(rec.ends[i] * SR)] for i in sorted(rec.starts)])
    gain = _rms(speech) / (10 ** (snr_db / 20))
    a[begin:] += noise[: len(a) - begin] * gain
    return dataclasses.replace(rec, audio=a / max(1.0, float(np.max(np.abs(a))) / 0.95))


def add_reverb(rec: Recording, rt60: float = 0.7, seed: int = 1) -> Recording:
    """A reverberant hall: exponentially decaying noise as the room's impulse response."""
    rng = np.random.default_rng(seed)
    n = int(rt60 * 1.5 * SR)
    t = np.arange(n) / SR
    ir = rng.normal(size=n) * np.exp(-6.9 * t / rt60)
    ir[0] = 1.0
    ir /= np.sqrt(np.sum(ir**2))
    size = 1 << int(np.ceil(np.log2(len(rec.audio) + n)))
    wet = np.fft.irfft(np.fft.rfft(rec.audio, size) * np.fft.rfft(ir, size), size)[: len(rec.audio)]
    a = rec.audio.copy()
    begin = int((FILE_BEEP + 0.5) * SR)
    a[begin:] = wet[begin:].astype(np.float32)
    return dataclasses.replace(rec, audio=a / max(1.0, float(np.max(np.abs(a))) / 0.95))


def scale(rec: Recording, db: float) -> Recording:
    """A quiet microphone (far from the speaker): everything after the beep, db quieter."""
    a = rec.audio.copy()
    begin = int((FILE_BEEP + 0.5) * SR)
    a[begin:] *= 10 ** (db / 20)
    return dataclasses.replace(rec, audio=a)


# ---------------------------------------------------------------- measurements in the page

# Installed before voice mode starts. Finds the sync beep in the audio the page captures, then
# times everything with the wall clock: Chrome's fake microphone plays the file in real time, so
# the wall clock since the beep is the file's clock. Counting captured samples would not do: if
# the capture drops audio under load, that count falls behind the file (seen once: 3.3 s lost).
# The gap between the two clocks is kept, to flag any audio lost on the way.
PAGE_PROBE = """
() => {
  window.__fs = { n: 0, beep: -1, beepWall: 0, lastT: 0, reach: [], hyps: [], lat: [], lost: 0 };
  const origHyp = window.onHyp;
  window.onHyp = function (text, ...rest) {
    window.__fs.hyps.push([window.__fs.now || 0, text, st.voiceWord]);
    return origHyp.call(this, text, ...rest);
  };
  const orig = WhisperEngine.prototype.onPCM;
  WhisperEngine.prototype.onPCM = function (f) {
    const F = window.__fs, now = performance.now();
    if (F.beep < 0) for (let i = 0; i < f.length; i++) if (Math.abs(f[i]) > 0.08) {
      F.beep = F.n + i; F.beepWall = now - (f.length - i) / 16; break;
    }
    F.n += f.length; F.lastT = now;
    if (F.beep >= 0) F.lost = Math.max(F.lost, (now - F.beepWall) / 1000 - (F.n - F.beep) / 16000);
    return orig.call(this, f);
  };
  setInterval(() => {
    const F = window.__fs;
    if (F.beep < 0) return;
    const t = (performance.now() - F.beepWall) / 1000 + %BEEP%;
    for (let w = 0; w <= st.voiceWord; w++) if (F.reach[w] == null) F.reach[w] = t;
    F.now = t;
    if (st.lat != null) F.lat.push(st.lat);
  }, 20);
}
""".replace("%BEEP%", str(FILE_BEEP))


@dataclasses.dataclass
class Result:
    case: str
    seconds: float
    words: int
    spoken: int
    reached_end: bool
    followed_2s: float  # share of spoken words reached at most 2 s after they were said
    median_delay: float  # seconds after the end of the word
    p90_delay: float
    max_delay: float
    early: int  # words the text passed before they were said (false jumps ahead)
    moved_in_silence: int  # words reached during a long silence that had not been said yet
    restarts: int = 0
    lost_audio: float = 0.0  # seconds of captured audio that never reached the page (Chrome's capture)
    note: str = ""
    early_words: list = dataclasses.field(default_factory=list)  # (index, word, seconds ahead)

    def row(self) -> str:
        return (
            f"| {self.case} | {self.seconds:.0f} s | {'yes' if self.reached_end else '**no**'} "
            f"| {self.followed_2s * 100:.1f}% | {self.median_delay:.2f} s | {self.p90_delay:.2f} s "
            f"| {self.early} | {self.moved_in_silence} |"
        )


def measure(
    case: str,
    rec: Recording,
    reach: list[float | None],
    restarts: int = 0,
    note: str = "",
    words: list[str] | None = None,
) -> Result:
    delays, early, in_silence, early_words = [], 0, 0, []
    for i in sorted(rec.starts):
        r = reach[i] if i < len(reach) else None
        if r is None:
            delays.append(float("inf"))
            continue
        delays.append(r - rec.ends[i])
        if r < rec.starts[i] - 0.25:
            early += 1
            early_words.append((i, words[i] if words else "", round(rec.starts[i] - r, 2)))
            if any(a <= r <= b for a, b in rec.silences):
                in_silence += 1
    d = np.array(delays)
    finite = d[np.isfinite(d)]
    last = rec.n_words - 1
    return Result(
        case=case,
        seconds=rec.seconds,
        words=rec.n_words,
        spoken=len(rec.starts),
        reached_end=last < len(reach) and reach[last] is not None,
        followed_2s=float(np.mean(d <= 2.0)),
        median_delay=float(np.median(finite)) if len(finite) else float("inf"),
        p90_delay=float(np.percentile(finite, 90)) if len(finite) else float("inf"),
        max_delay=float(finite.max()) if len(finite) else float("inf"),
        early=early,
        moved_in_silence=in_silence,
        restarts=restarts,
        note=note,
        early_words=early_words,
    )
