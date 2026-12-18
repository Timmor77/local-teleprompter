"""Make a test recording of a script, read by a synthetic voice (macOS only: `say`).

Usage (from the teleprompter folder):
    uv run python tools/make_demo_audio.py                      # script.txt → rehearsals/demo/audio.wav
    uv run python tools/make_demo_audio.py --skip 2 --out rehearsals/demo/skip.wav

The result (16 kHz mono WAV) can be played into voice mode with Settings → Voice →
"Test with an audio file", to check the tracking without speaking. Cues become silences.
--skip n leaves out the n-th text line (counting from 1), to test how the tracking catches up.

The recording is made on your Mac with its own voices: it is not shipped with the project.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import shutil
import subprocess
import tempfile

from make_rhythm import ROOT, read_script, script_lines, spoken_parts


def say_text(txt: str, skip: int = 0) -> str:
    """The script as text for `say`, with [[slnc ms]] silences for cues and slide changes."""
    out, n = [], 0
    for kind, line in script_lines(txt):
        if kind == "click":
            out.append("[[slnc 400]]")
        elif kind == "cue":
            m = re.search(r"(\d+(?:[.,]\d+)?)\s*s\b", line, re.I)
            ms = 3000 if "VIDEO" in line.upper() else 1000
            if m:
                ms = round(float(m.group(1).replace(",", ".")) * 1000)
            out.append(f"[[slnc {min(ms, 10000)}]]")
        else:
            n += 1
            if n != skip:
                out.append(" ".join(p.strip() for p in spoken_parts(line)).replace("[[", "["))
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--script", type=pathlib.Path, default=ROOT / "script.txt")
    ap.add_argument("--out", type=pathlib.Path, default=ROOT / "rehearsals" / "demo" / "audio.wav")
    ap.add_argument("--voice", default="Samantha", help="a voice from `say -v '?'`")
    ap.add_argument("--rate", type=int, default=170, help="words per minute")
    ap.add_argument("--skip", type=int, default=0, help="leave out the n-th text line")
    a = ap.parse_args(argv)
    if not (shutil.which("say") and shutil.which("afconvert")):
        raise SystemExit("This tool needs macOS (say and afconvert).")
    voices = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, check=True).stdout
    voice = ["-v", a.voice] if re.search(rf"^{re.escape(a.voice)}\s", voices, re.M) else []
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as d:
        txt, aiff = pathlib.Path(d) / "t.txt", pathlib.Path(d) / "t.aiff"
        txt.write_text(say_text(read_script(a.script), a.skip), encoding="utf-8")
        subprocess.run(["say", *voice, "-r", str(a.rate), "-f", str(txt), "-o", str(aiff)], check=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(a.out)], check=True)
    print(f"Wrote {a.out}")


if __name__ == "__main__":
    main()
