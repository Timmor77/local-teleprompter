"""Stand-ins for Whisper, so that tests run anywhere, fast, and without a model.

Functions used by the spawned Whisper process must be importable top-level objects."""

from __future__ import annotations

import time

import numpy as np


def echo(audio: np.ndarray, prompt: str) -> str:
    """Says how much audio it got, and the prompt."""
    return f"{len(audio)} samples{' · ' + prompt if prompt else ''}"


def boom(audio: np.ndarray, prompt: str) -> str:
    if len(audio) > 16000:  # the 1 s warm-up decode succeeds
        raise ValueError("broken decoder")
    return ""


def cannot_load(audio: np.ndarray, prompt: str) -> str:
    raise RuntimeError("model missing")


def slow(audio: np.ndarray, prompt: str) -> str:
    if len(audio) > 16000:
        time.sleep(0.5)
    return "slow"


class ScriptReader:
    """Pretends to hear a script being read: each decode hears `step` more words, and returns
    the last `window` words, like Whisper decoding the last few seconds of audio."""

    def __init__(self, words: list[str], step: int = 2, window: int = 10):
        self.words, self.step, self.window, self.n = words, step, window, 0

    def __call__(self, audio: np.ndarray, prompt: str) -> str:
        if len(audio) == 16000 and not audio.any():  # warm-up decode
            return ""
        self.n = min(len(self.words), self.n + self.step)
        return " ".join(self.words[max(0, self.n - self.window) : self.n])


class FakeDecoder:
    """In-process replacement for server.Decoder (same interface, no subprocess)."""

    def __init__(self, transcriber=echo, state: str = "ready"):
        self.transcriber = transcriber
        self.ready = state == "ready"
        self.unavailable = "Local Whisper is not available (test)." if state == "unavailable" else ""
        self.restarts = 1 if state == "restarting" else 0
        self.default_backend = False
        self.calls: list[tuple[int, str]] = []

    @property
    def state(self) -> str:
        if self.unavailable:
            return "unavailable"
        if self.ready:
            return "ready"
        return "restarting" if self.restarts else "loading"

    def launch(self):
        return None

    async def decode(self, audio: np.ndarray, prompt: str) -> str | None:
        if not self.ready:
            return None
        self.calls.append((len(audio), prompt))
        return self.transcriber(audio, prompt)

    async def close(self) -> None:
        self.ready = False


def loads_forever_and_forks(audio: np.ndarray, prompt: str) -> str:
    """Never finishes loading, and leaves a child process that keeps the pipe to the server open
    after the worker is killed (as multiprocessing's resource tracker did on CI)."""
    import os

    if os.fork() == 0:
        time.sleep(8)
        os._exit(0)
    time.sleep(3600)
    return ""
