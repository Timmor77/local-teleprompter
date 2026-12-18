from __future__ import annotations

import asyncio
import pathlib
import shutil
import threading
import wave

import numpy as np
import pytest
from aiohttp import web

import server

REPO = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture
def data_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    """A data folder with the sample script, like a fresh download."""
    d = tmp_path / "data"
    d.mkdir()
    shutil.copy(REPO / "script.txt", d / "script.txt")
    return d


def tone_wav(path: pathlib.Path, seconds: float = 3.0, rate: int = 48000, amp: float = 0.3) -> pathlib.Path:
    """A loud, steady tone: passes the speech threshold, so the server decodes continuously."""
    t = np.arange(int(seconds * rate)) / rate
    a = amp * np.sin(2 * np.pi * 220 * t) * (1 + 0.3 * np.sin(2 * np.pi * 3 * t)) / 1.3
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((a * 32767).astype("<i2").tobytes())
    return path


class LiveServer:
    """The real aiohttp app on a free port, in a background thread (for the browser tests)."""

    def __init__(self, app: web.Application):
        self.app = app
        self.loop = asyncio.new_event_loop()
        self.started = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.port = 0
        self.runner: web.AppRunner | None = None

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.runner = web.AppRunner(self.app)
        self.loop.run_until_complete(self.runner.setup())
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        self.loop.run_until_complete(site.start())
        self.port = self.runner.addresses[0][1]
        self.started.set()
        self.loop.run_forever()

    def __enter__(self) -> LiveServer:
        self.thread.start()
        assert self.started.wait(10)
        return self

    def __exit__(self, *exc) -> None:
        assert self.runner is not None
        asyncio.run_coroutine_threadsafe(self.runner.cleanup(), self.loop).result(15)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"


@pytest.fixture
def live(data_dir):
    """Factory: live(decoder) starts the server with that decoder."""
    servers: list[LiveServer] = []

    def start(decoder=None, **kw) -> LiveServer:
        from fakes import FakeDecoder

        s = LiveServer(server.make_app(data_dir, decoder or FakeDecoder(), **kw)).__enter__()
        servers.append(s)
        return s

    yield start
    for s in servers:
        s.__exit__()
