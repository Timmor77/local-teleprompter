"""The HTTP / WebSocket server, with a fake speech recognizer."""

from __future__ import annotations

import asyncio
import json
import wave

import numpy as np
import pytest
from aiohttp import WSCloseCode, WSMsgType, WSServerHandshakeError

import server
from fakes import FakeDecoder

SR = server.SR


def tone(seconds: float, amp: float = 0.3, rate: int = SR) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return (amp * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


# ---------------------------------------------------------------- helpers


def test_peak_rms():
    assert server.peak_rms(np.zeros(SR, np.float32)) == 0
    assert server.peak_rms(np.ones(100, np.float32)) == 0  # shorter than one 100 ms frame
    a = np.concatenate([np.zeros(SR), tone(0.5, 0.5)])
    assert server.peak_rms(a) == pytest.approx(0.5 / np.sqrt(2), rel=0.01)


@pytest.mark.parametrize(
    ("raw", "safe"),
    [
        ("2026-12-11_101010", "2026-12-11_101010"),
        ("../../etc/passwd", "etcpasswd"),
        ("", "unnamed"),
        ("...", "unnamed"),
        ("répétition 1", "rptition1"),
        ("x" * 100, "x" * 64),
    ],
)
def test_safe_id(raw, safe):
    assert server.safe_id(raw) == safe


def test_pcm():
    assert server.pcm(b"abc") is None
    assert server.pcm(b"") is not None
    a = np.array([0.5, -0.25], np.float32)
    assert np.array_equal(server.pcm(a.tobytes()), a)


@pytest.mark.parametrize(
    ("host", "name"),
    [("127.0.0.1:8766", "127.0.0.1"), ("localhost", "localhost"), ("[::1]:8766", "[::1]"), ("evil.com:80", "evil.com")],
)
def test_hostname(host, name):
    assert server._hostname(host) == name


def test_hf_hub_cache(monkeypatch, tmp_path):
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    assert server.hf_hub_cache() == tmp_path / "hf" / "hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "direct"))
    assert server.hf_hub_cache() == tmp_path / "direct"
    assert not server.model_cached("nobody/nothing")
    (tmp_path / "direct" / "models--nobody--nothing").mkdir(parents=True)
    assert server.model_cached("nobody/nothing")


def read_wav(path):
    with wave.open(str(path)) as w:
        return w.getnchannels(), w.getsampwidth(), w.getframerate(), w.readframes(w.getnframes())


def test_recorder_16bit(tmp_path):
    a = tone(0.3)
    rec = server.Recorder(tmp_path, "r1")
    rec.write(a)
    rec.close()
    assert rec.path == tmp_path / "r1" / "whisper-16k.wav"
    ch, width, rate, raw = read_wav(rec.path)
    assert (ch, width, rate) == (1, 2, SR)
    back = np.frombuffer(raw, "<i2") / 32767
    assert np.abs(back - a).max() < 1 / 32767 + 1e-6


def test_recorder_24bit_stereo(tmp_path):
    left, right = tone(0.2, 0.5, 48000), tone(0.2, 0.25, 48000)
    inter = np.stack([left, -right], axis=1).reshape(-1)
    rec = server.Recorder(tmp_path, "r2", "mic-original", 48000, 2, 3)
    rec.write(inter)
    rec.write(np.array([0.1], np.float32))  # half a frame: dropped, the file stays aligned
    rec.close()
    ch, width, rate, raw = read_wav(rec.path)
    assert (ch, width, rate) == (2, 3, 48000)
    b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
    i = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
    i = np.where(i >= 1 << 23, i - (1 << 24), i) / 8388607
    assert np.abs(i[0::2] - left).max() < 2e-7
    assert np.abs(i[1::2] + right).max() < 2e-7


def test_recorder_clips_and_never_overwrites(tmp_path):
    first = server.Recorder(tmp_path, "same")
    first.write(np.array([2.0, -3.0, np.nan, np.inf], np.float32))
    first.close()
    second = server.Recorder(tmp_path, "same")
    second.close()
    third = server.Recorder(tmp_path, "same")
    third.close()
    assert [p.name for p in (first.path, second.path, third.path)] == [
        "whisper-16k.wav",
        "whisper-16k-2.wav",
        "whisper-16k-3.wav",
    ]
    raw = read_wav(first.path)[3]
    assert list(np.frombuffer(raw, "<i2")) == [32767, -32767, 0, 32767]


# ---------------------------------------------------------------- HTTP


@pytest.fixture
def fake():
    return FakeDecoder()


@pytest.fixture
async def client(aiohttp_client, data_dir, fake):
    return await aiohttp_client(server.make_app(data_dir, fake))


async def test_index(client):
    for path in ("/", "/teleprompter.html"):
        r = await client.get(path)
        assert r.status == 200
        assert r.headers["Cache-Control"] == "no-store"
        assert "<title>Teleprompter</title>" in await r.text()


async def test_script(client, data_dir, monkeypatch):
    r = await client.get("/script.txt")
    assert r.status == 200
    assert r.headers["Content-Type"].startswith("text/plain")
    assert await r.text() == (data_dir / "script.txt").read_text(encoding="utf-8")
    (data_dir / "script.txt").unlink()  # falls back to the sample next to server.py
    assert await (await client.get("/script.txt")).text() == (server.ROOT / "script.txt").read_text(encoding="utf-8")
    monkeypatch.setattr(server, "ROOT", data_dir)
    assert (await client.get("/script.txt")).status == 404


async def test_health(client):
    j = await (await client.get("/api/health")).json()
    assert j == {
        "ok": True,
        "version": server.__version__,
        "model": server.MODEL,
        "whisper": "ready",
        "whisper_ready": True,
        "restarts": 0,
    }


async def test_settings_roundtrip(client, data_dir):
    assert await (await client.get("/api/settings")).json() == {}
    s = {"fontSize": 90, "aliases": "gee one = g1", "note": "é ✓"}
    r = await client.post("/api/settings", json=s)
    assert r.status == 200
    assert await (await client.get("/api/settings")).json() == s
    assert json.loads((data_dir / "settings.json").read_text(encoding="utf-8")) == s
    assert not list(data_dir.glob("*.tmp"))


@pytest.mark.parametrize("body", ["[1, 2]", "not json", '"text"', "null"])
async def test_settings_rejects_non_objects(client, data_dir, body):
    r = await client.post("/api/settings", data=body, headers={"Content-Type": "application/json"})
    assert r.status == 400
    assert not (data_dir / "settings.json").exists()


async def test_settings_corrupt_file(client, data_dir):
    (data_dir / "settings.json").write_text("{broken", encoding="utf-8")
    assert await (await client.get("/api/settings")).json() == {}
    (data_dir / "settings.json").write_text("[1]", encoding="utf-8")
    assert await (await client.get("/api/settings")).json() == {}


async def test_rehearsal_journal(client, data_dir):
    r = await client.post("/api/rehearsal", json={"id": "../../2026-12-11_101010", "reach": [0, 1.5]})
    assert await r.json() == {"ok": True, "dir": "2026-12-11_101010"}
    j = data_dir / "rehearsals" / "2026-12-11_101010" / "journal.json"
    assert json.loads(j.read_text(encoding="utf-8"))["reach"] == [0, 1.5]
    lst = await (await client.get("/api/rehearsals")).json()
    assert lst == [{"id": "2026-12-11_101010", "audio": [], "journal": True}]


async def test_rehearsal_audio(client, data_dir):
    rec = server.Recorder(data_dir / "rehearsals", "r1")
    rec.write(tone(0.1))
    rec.close()
    r = await client.get("/api/rehearsals/r1/whisper-16k.wav")
    assert r.status == 200
    assert (await r.read())[:4] == b"RIFF"
    assert (await (await client.get("/api/rehearsals")).json())[0]["audio"] == ["whisper-16k.wav"]
    (data_dir / "secret.wav").write_bytes(b"RIFF")
    for bad in (
        "/api/rehearsals/r1/missing.wav",
        "/api/rehearsals/r1/journal.json",
        "/api/rehearsals/r1/..%2F..%2Fsecret.wav",
        "/api/rehearsals/..%2F/secret.wav",
        "/api/rehearsals/r1/a..wav",
        "/api/rehearsals/r.1/whisper-16k.wav",
    ):
        assert (await client.get(bad)).status == 404, bad


async def test_rhythm(client, data_dir):
    assert (await client.get("/api/rhythm")).status == 204
    (data_dir / "rhythm.json").write_text('{"id": "x", "s": [0], "e": [1]}', encoding="utf-8")
    r = await client.get("/api/rhythm")
    assert r.status == 200
    assert (await r.json())["id"] == "x"


async def test_body_size_limit(aiohttp_client, data_dir):
    c = await aiohttp_client(server.make_app(data_dir, FakeDecoder(), max_body=1000))
    r = await c.post("/api/settings", json={"x": "y" * 2000})
    assert r.status == 413


# ---------------------------------------------------------------- only this computer's own page


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example"},  # DNS rebinding
        {"Host": "evil.example:8766"},
        {"Origin": "http://evil.example"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:1"},  # another local server
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
    ],
)
async def test_foreign_requests_refused(client, data_dir, headers):
    assert (await client.get("/api/settings", headers=headers)).status == 403
    assert (await client.post("/api/settings", json={"x": 1}, headers=headers)).status == 403
    assert (await client.get("/script.txt", headers=headers)).status == 403
    assert not (data_dir / "settings.json").exists()


async def test_own_page_allowed(client):
    origin = f"http://{client.host}:{client.port}"
    ok = [{}, {"Origin": origin}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"}]
    for headers in ok:
        assert (await client.post("/api/settings", json={"x": 1}, headers=headers)).status == 200
    assert (await client.get("/", headers={"Host": f"localhost:{client.port}"})).status == 200


async def test_foreign_websocket_refused(client):
    for path in ("/asr", "/raw?id=x"):
        with pytest.raises(WSServerHandshakeError) as e:
            await client.ws_connect(path, origin="http://evil.example")
        assert e.value.status == 403


# ---------------------------------------------------------------- WebSocket: speech recognition


async def receive(ws, kind: str, timeout: float = 5.0) -> dict:
    async def wait():
        while True:
            m = await ws.receive_json()
            if m.get("type") == kind:
                return m

    return await asyncio.wait_for(wait(), timeout)


async def test_asr_decodes_speech(client, fake):
    ws = await client.ws_connect("/asr")
    await ws.send_json({"type": "prompt", "text": "Acme, Kubernetes"})
    await ws.send_bytes(tone(0.5).tobytes())
    m = await receive(ws, "hyp")
    assert m["text"].startswith("8000 samples · Acme, Kubernetes")
    assert m["lat"] >= 0
    assert fake.calls[0] == (8000, "Acme, Kubernetes")
    await ws.close()


async def test_asr_window_and_threshold(client, fake):
    ws = await client.ws_connect("/asr")
    await ws.send_json({"type": "config", "vad": 0.5, "window": 2})
    await ws.send_bytes(tone(0.5).tobytes())  # quieter than the threshold: nothing decoded
    await asyncio.sleep(0.4)
    assert fake.calls == []
    await ws.send_json({"type": "config", "vad": 0.01, "window": 99})  # clamped to 8 s
    await ws.send_bytes(tone(0.5).tobytes())
    await receive(ws, "hyp")
    assert fake.calls[-1][0] == 16000  # the whole buffer (1 s) fits in the window
    await ws.close()


async def test_asr_silence_not_decoded(client, fake):
    ws = await client.ws_connect("/asr")
    for _ in range(5):
        await ws.send_bytes(np.zeros(4000, np.float32).tobytes())
    await asyncio.sleep(0.5)
    assert fake.calls == []
    await ws.close()


async def test_asr_survives_bad_messages(client):
    ws = await client.ws_connect("/asr")
    await ws.send_bytes(b"\x00\x01\x02")  # not whole float32 samples
    await ws.send_str("{not json")
    await ws.send_str("[1, 2]")
    await ws.send_json({"type": "config", "vad": "loud", "window": None})
    await ws.send_json({"type": "record", "id": ["not", "a", "string"]})
    await ws.send_bytes(tone(0.5).tobytes())
    assert (await receive(ws, "hyp"))["text"].startswith("8000 samples")
    await ws.close()


async def test_asr_records_what_whisper_hears(client, data_dir):
    ws = await client.ws_connect("/asr")
    await ws.send_json({"type": "record", "id": "2026-12-11_120000"})
    assert (await receive(ws, "recording"))["path"] == "2026-12-11_120000/whisper-16k.wav"
    a = tone(0.25)
    await ws.send_bytes(a.tobytes())
    await ws.send_bytes(a.tobytes())
    await ws.send_json({"type": "record", "id": None})  # stop
    await asyncio.sleep(0.2)
    ch, width, rate, raw = read_wav(data_dir / "rehearsals" / "2026-12-11_120000" / "whisper-16k.wav")
    assert (ch, width, rate) == (1, 2, SR)
    assert len(raw) == 2 * 2 * len(a)
    await ws.close()


@pytest.mark.parametrize(
    ("state", "text"),
    [("loading", "Whisper is loading…"), ("restarting", "Whisper is restarting…"), ("unavailable", "not available")],
)
async def test_asr_status_when_not_ready(aiohttp_client, data_dir, state, text):
    c = await aiohttp_client(server.make_app(data_dir, FakeDecoder(state=state)))
    ws = await c.ws_connect("/asr")
    assert text in (await receive(ws, "status"))["text"]
    await ws.close()


async def test_status_text_mentions_download(monkeypatch):
    d = server.Decoder()
    monkeypatch.setattr(server, "model_cached", lambda model=server.MODEL: False)
    assert "downloading" in server._status_text(d)
    monkeypatch.setattr(server, "model_cached", lambda model=server.MODEL: True)
    assert server._status_text(d) == "Whisper is loading…"


async def test_shutdown_closes_websockets(aiohttp_client, data_dir):
    c = await aiohttp_client(server.make_app(data_dir, FakeDecoder()))
    asr = await c.ws_connect("/asr")
    raw = await c.ws_connect("/raw?id=x")
    await c.app.shutdown()
    for ws in (asr, raw):
        msg = await asyncio.wait_for(ws.receive(), 3)
        assert msg.type == WSMsgType.CLOSE
        assert ws.close_code == WSCloseCode.GOING_AWAY


# ---------------------------------------------------------------- WebSocket: original microphone


async def wait_for_wav(path, frames: int, timeout: float = 3.0):
    t = 0.0
    while t < timeout:
        try:
            with wave.open(str(path)) as w:
                if w.getnframes() == frames:
                    return
        except (FileNotFoundError, EOFError, wave.Error):
            pass
        await asyncio.sleep(0.05)
        t += 0.05
    raise AssertionError(f"{path} never got {frames} frames")


async def test_raw_records_native_format(client, data_dir):
    ws = await client.ws_connect("/raw?id=r9&sr=44100&ch=2")
    stereo = np.stack([tone(0.1, 0.5, 44100), tone(0.1, 0.1, 44100)], axis=1).reshape(-1)
    await ws.send_bytes(stereo.tobytes())
    await ws.send_bytes(b"\x00")  # malformed: ignored
    await ws.close()
    path = data_dir / "rehearsals" / "r9" / "mic-original.wav"
    await wait_for_wav(path, 4410)
    ch, width, rate, _ = read_wav(path)
    assert (ch, width, rate) == (2, 3, 44100)


async def test_raw_parameters(client, data_dir):
    with pytest.raises(WSServerHandshakeError) as e:
        await client.ws_connect("/raw?id=x&sr=fast")
    assert e.value.status == 400
    ws = await client.ws_connect("/raw?id=clamped&sr=1&ch=99")
    await ws.close()
    path = data_dir / "rehearsals" / "clamped" / "mic-original.wav"
    await wait_for_wav(path, 0)
    ch, _, rate, _ = read_wav(path)
    assert (ch, rate) == (8, 8000)


# ---------------------------------------------------------------- command line


def test_main_version(capsys):
    with pytest.raises(SystemExit) as e:
        server.main(["--version"])
    assert e.value.code == 0
    assert server.__version__ in capsys.readouterr().out


def test_main_runs(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)  # main() may set it: restored afterwards

    def fake_run_app(app, host, port, print):
        seen.update(app=app, host=host, port=port)

    monkeypatch.setattr(server.web, "run_app", fake_run_app)
    server.main(["--port", "9999", "--data-dir", str(tmp_path / "talks")])
    assert seen["host"] == "127.0.0.1"  # never listens on the network
    assert seen["port"] == 9999
    assert seen["app"][server.DATA] == (tmp_path / "talks").resolve()
    assert (tmp_path / "talks").is_dir()


# ---------------------------------------------------------------- fuzzing: whatever arrives, the server keeps working


def junk(rng: np.random.Generator, depth: int = 0):
    """A random JSON-like value: numbers (NaN and infinities too), strings, lists, objects."""
    k = int(rng.integers(0, 9 if depth < 3 else 6))
    if k == 0:
        return None
    if k == 1:
        return bool(rng.integers(0, 2))
    if k == 2:
        return float(rng.choice([np.nan, np.inf, -np.inf, 1e308, -0.0, rng.normal() * 1e6]))
    if k == 3:
        return int(rng.integers(-(2**62), 2**62))
    if k in (4, 5):
        pool = ["", "../..", "<img src=x onerror=alert(1)>", "é✓🎤", "\x00\x1f", "a" * 5000, "CON", "/etc/passwd"]
        return str(rng.choice(pool)) if rng.random() < 0.7 else rng.bytes(12).hex()
    if k == 6:
        return [junk(rng, depth + 1) for _ in range(int(rng.integers(0, 5)))]
    keys = ["type", "vad", "window", "text", "id", "x", "", "__proto__"]
    return {str(rng.choice(keys)): junk(rng, depth + 1) for _ in range(int(rng.integers(0, 5)))}


async def test_asr_fuzz(client, fake, data_dir):
    """Hundreds of malformed frames and control messages, then normal audio: still decoded."""
    rng = np.random.default_rng(2026)
    ws = await client.ws_connect("/asr")
    for _ in range(400):
        k = int(rng.integers(0, 7))
        if k == 0:
            await ws.send_bytes(rng.bytes(int(rng.integers(0, 70))))  # any length, not whole samples
        elif k == 1:
            await ws.send_bytes(np.full(int(rng.integers(1, 4000)), np.nan, np.float32).tobytes())
        elif k == 2:
            vals = rng.choice([np.inf, -np.inf, 1e30, -1e30], size=int(rng.integers(1, 4000)))
            await ws.send_bytes(vals.astype(np.float32).tobytes())
        elif k == 3:
            await ws.send_str(rng.bytes(int(rng.integers(0, 200))).decode("latin-1"))
        elif k == 4:
            msg = junk(rng)
            if isinstance(msg, dict) and rng.random() < 0.8:
                msg["type"] = str(rng.choice(["config", "prompt", "record", "nope"]))
            await ws.send_str(json.dumps(msg))  # NaN and Infinity included: Python's json reads them
        elif k == 5:
            await ws.send_bytes(b"")
        else:
            await ws.send_bytes(tone(float(rng.uniform(0.01, 0.3))).tobytes())
    await ws.send_json({"type": "config", "vad": 0.01, "window": 5})
    await ws.send_json({"type": "record", "id": ""})  # stop any recording a fuzz message started
    fake.calls.clear()
    await ws.send_bytes(tone(0.5).tobytes())
    m = await receive(ws, "hyp", timeout=10)
    assert "samples" in m["text"]
    assert not ws.closed
    await ws.close()
    for f in (data_dir / "rehearsals").rglob("*") if (data_dir / "rehearsals").exists() else []:
        assert data_dir / "rehearsals" in f.parents  # nothing written outside rehearsals/


async def test_http_fuzz(client, data_dir):
    """Random paths and bodies: never a server error, never a file from outside rehearsals/."""
    rng = np.random.default_rng(7)
    (data_dir / "secret.txt").write_text("secret", encoding="utf-8")
    parts = ["..", "%2e%2e", "..%2F", "%2F", "secret.txt", "whisper-16k.wav", "r1", "", "%00", "a" * 300, "~", "%5C"]
    for _ in range(300):
        path = "/api/rehearsals/" + "/".join(str(rng.choice(parts)) for _ in range(int(rng.integers(1, 4))))
        r = await client.get(path)
        assert r.status < 500, path
        assert b"secret" not in await r.read(), path
    for _ in range(200):
        body = json.dumps(junk(rng))
        for url in ("/api/settings", "/api/rehearsal"):
            r = await client.post(url, data=body, headers={"content-type": "application/json"})
            assert r.status < 500, (url, body[:200])
        s = await client.get("/api/settings")
        assert s.status == 200
        assert isinstance(await s.json(), dict)
    for f in data_dir.rglob("*"):
        assert f == data_dir / "secret.txt" or f.name in ("script.txt", "settings.json") or "rehearsals" in f.parts
