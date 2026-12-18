"""The Whisper process supervisor: real subprocesses, fake speech recognition."""

from __future__ import annotations

import asyncio
import time

import numpy as np
import pytest

import fakes
import server

AUDIO = np.full(32000, 0.1, np.float32)


async def started(dec: server.Decoder, timeout: float = 60) -> server.Decoder:
    task = dec.launch()
    assert task is not None
    await asyncio.wait_for(asyncio.shield(task), timeout)
    assert dec.ready
    return dec


async def wait_ready(dec: server.Decoder, timeout: float = 60) -> None:
    t0 = time.monotonic()
    while not dec.ready:
        assert time.monotonic() - t0 < timeout, "the worker never came back"
        await asyncio.sleep(0.05)


async def test_decode():
    dec = await started(server.Decoder(fakes.echo))
    try:
        assert dec.state == "ready"
        assert await dec.decode(AUDIO, "names") == "32000 samples · names"
        assert await dec.decode(AUDIO[:100], "") == "100 samples"
        assert dec.restarts == 0
    finally:
        await dec.close()
    assert dec.proc is None
    assert not dec.ready


async def test_hang_is_detected_and_recovered():
    dec = await started(server.Decoder(fakes.echo, decode_timeout=1.0, hang_at=2))
    try:
        old = dec.proc
        assert await dec.decode(AUDIO, "") == "32000 samples"
        t0 = time.monotonic()
        assert await dec.decode(AUDIO, "") is None  # the 2nd decode hangs
        assert time.monotonic() - t0 < 3
        assert dec.restarts == 1
        assert dec.state == "restarting"
        assert not old.is_alive()  # the stuck process was killed
        assert await dec.decode(AUDIO, "") is None  # still restarting: no waiting
        await wait_ready(dec)
        assert await dec.decode(AUDIO, "") == "32000 samples"  # simulated failures happen once
        assert dec.restarts == 1
    finally:
        await dec.close()


async def test_crash_is_detected_and_recovered():
    dec = await started(server.Decoder(fakes.echo, crash_at=1))
    try:
        assert await dec.decode(AUDIO, "") is None
        assert dec.restarts == 1
        await wait_ready(dec)
        assert await dec.decode(AUDIO, "") == "32000 samples"
    finally:
        await dec.close()


async def test_dead_process_is_restarted():
    dec = await started(server.Decoder(fakes.echo))
    try:
        dec.proc.kill()
        dec.proc.join(5)
        assert await dec.decode(AUDIO, "") is None
        assert dec.restarts == 1
        await wait_ready(dec)
        assert await dec.decode(AUDIO, "") == "32000 samples"
    finally:
        await dec.close()


async def test_errors_are_reported_not_fatal():
    dec = await started(server.Decoder(fakes.boom))
    try:
        assert await dec.decode(AUDIO, "") is None
        assert dec.ready
        assert dec.restarts == 0
    finally:
        await dec.close()


async def test_concurrent_decodes_are_serialised():
    dec = await started(server.Decoder(fakes.slow))
    try:
        t0 = time.monotonic()
        out = await asyncio.gather(*(dec.decode(AUDIO, "") for _ in range(3)))
        assert out == ["slow"] * 3
        assert time.monotonic() - t0 >= 1.4  # one at a time
    finally:
        await dec.close()


async def test_env_hooks(monkeypatch):
    monkeypatch.setenv("TELEPROMPTER_TEST_HANG", "3")
    monkeypatch.setenv("TELEPROMPTER_TEST_CRASH", "oops")
    dec = server.Decoder(fakes.echo)
    assert (dec.hang_at, dec.crash_at) == (3, 0)


class FakeConn:
    """Answers with a stale reply (an abandoned request) before the right one."""

    def __init__(self):
        self.sent = []
        self.replies = []

    def send(self, msg):
        self.sent.append(msg)
        seq = msg[0]
        self.replies = [(seq - 1, "ok", "stale"), (seq, "ok", "fresh")]

    def poll(self, timeout=None):
        return bool(self.replies)

    def recv(self):
        return self.replies.pop(0)


class AliveProc:
    def is_alive(self):
        return True

    def kill(self):
        pass

    def join(self, timeout=None):
        pass


async def test_stale_answers_are_dropped():
    dec = server.Decoder(fakes.echo)
    dec.proc, dec.conn, dec.ready = AliveProc(), FakeConn(), True
    assert await dec.decode(AUDIO, "") == "fresh"
    assert await dec.decode(AUDIO, "") == "fresh"
    assert [m[0] for m in dec.conn.sent] == [1, 2]


async def test_unavailable_without_mlx(monkeypatch):
    monkeypatch.setattr(server, "whisper_available", lambda: False)
    dec = server.Decoder()
    assert dec.launch() is None
    assert dec.state == "unavailable"
    assert "Apple Silicon" in dec.unavailable
    assert await dec.decode(AUDIO, "") is None
    await dec.close()


async def test_close_while_loading_leaves_no_process():
    dec = server.Decoder(fakes.cannot_load, start_timeout=30)
    dec.launch()
    await asyncio.sleep(1.5)  # the worker fails to load: the supervisor retries
    t0 = time.monotonic()
    await dec.close()
    assert time.monotonic() - t0 < 5
    assert dec.starting is None
    assert dec.proc is None
    assert dec.state != "ready"


@pytest.mark.skipif(not server.whisper_available(), reason="needs mlx-whisper (Apple Silicon)")
def test_whisper_available():
    assert server.whisper_available()


async def test_close_is_quick_even_if_the_pipe_stays_open():
    """Regression: a long wait on the pipe in a thread held up the server's exit on macOS CI."""
    loop = asyncio.get_running_loop()
    dec = server.Decoder(fakes.loads_forever_and_forks)
    dec.launch()
    await asyncio.sleep(1.5)  # the worker is "loading", and its child holds the pipe
    t0 = time.monotonic()
    await dec.close()
    await asyncio.wait_for(loop.shutdown_default_executor(), 2)  # what Python waits for at exit
    assert time.monotonic() - t0 < 2
