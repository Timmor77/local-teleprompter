"""Local teleprompter server: serves the page and runs speech recognition (Whisper, via MLX).

Run:  uv run python server.py --open     (or double-click "Start Teleprompter.command")
Everything stays on this computer: http://127.0.0.1:8766
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import functools
import importlib.util
import json
import multiprocessing as mp
import os
import pathlib
import subprocess
import sys
import time
import traceback
import wave
import weakref
import webbrowser
from collections.abc import Callable
from typing import Any

import numpy as np
from aiohttp import WSCloseCode, WSMsgType, web

# mlx_whisper is only imported inside the Whisper process (see transcribe):
# the server process itself never touches the GPU.

__version__ = "1.0.0"

ROOT = pathlib.Path(__file__).resolve().parent
PAGE = ROOT / "teleprompter.html"
MODEL = os.environ.get("TELEPROMPTER_MODEL", "mlx-community/whisper-large-v3-turbo")
DEFAULT_PORT = 8766
SR = 16000
DECODE_TIMEOUT = 4.0  # no answer after this: Whisper is considered stuck and restarted
START_TIMEOUT = 180.0  # loading the model (not the first download, which happens before)
POLL_SLICE = 0.25  # longest uninterruptible wait on the Whisper pipe (see Decoder._poll)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}

Transcriber = Callable[[np.ndarray, str], str]


# ---------------------------------------------------------------- speech recognition


def whisper_available() -> bool:
    """MLX Whisper needs Apple Silicon and the mlx-whisper package."""
    return importlib.util.find_spec("mlx_whisper") is not None


def hf_hub_cache() -> pathlib.Path:
    if os.environ.get("HF_HUB_CACHE"):
        return pathlib.Path(os.environ["HF_HUB_CACHE"]).expanduser()
    home = os.environ.get("HF_HOME") or os.path.join(os.environ.get("XDG_CACHE_HOME", "~/.cache"), "huggingface")
    return pathlib.Path(home).expanduser() / "hub"


def model_cached(model: str = MODEL) -> bool:
    return (hf_hub_cache() / ("models--" + model.replace("/", "--"))).exists()


def transcribe(audio: np.ndarray, prompt: str, model: str = MODEL) -> str:
    import mlx_whisper

    r = mlx_whisper.transcribe(
        audio,
        path_or_hf_repo=model,
        language="en",
        task="transcribe",
        temperature=0.0,
        condition_on_previous_text=False,
        initial_prompt=prompt or None,
        no_speech_threshold=0.6,
        logprob_threshold=-1.0,
        compression_ratio_threshold=2.4,
        fp16=True,
        verbose=None,
    )
    keep = [
        s["text"].strip()
        for s in r.get("segments", [])
        if not (s.get("no_speech_prob", 0) > 0.6 and s.get("avg_logprob", 0) < -0.7)
    ]
    return " ".join(keep).strip()


def _worker(conn, fn: Transcriber, hang_at: int, crash_at: int) -> None:
    """Separate process running Whisper alone. If it hangs, the server kills and restarts it.

    hang_at / crash_at (tests only): hang or crash on the n-th decode."""
    fn(np.zeros(SR, np.float32), "")  # load the model
    conn.send(("ready", None))
    n = 0
    while True:
        try:
            msg = conn.recv()
        except (EOFError, OSError):  # the server is gone
            break
        if msg is None:
            break
        n += 1
        if hang_at and n == hang_at:
            time.sleep(3600)
        if crash_at and n == crash_at:
            os._exit(1)
        seq, audio, prompt = msg
        try:
            conn.send((seq, "ok", fn(np.frombuffer(audio, np.float32), prompt)))
        except Exception as e:
            conn.send((seq, "err", repr(e)))


def _env_int(name: str) -> int:
    try:
        return int(os.environ.get(name, "0"))
    except ValueError:
        return 0


class Decoder:
    """Drives the Whisper process. If it hangs (no answer within decode_timeout) or crashes,
    it is killed and restarted. Each request is numbered so that a late answer to an earlier,
    abandoned request is never taken for the current one.

    state: "loading" → "ready" (→ "restarting" → "ready"…), or "unavailable"."""

    def __init__(
        self,
        transcriber: Transcriber | None = None,
        *,
        decode_timeout: float = DECODE_TIMEOUT,
        start_timeout: float = START_TIMEOUT,
        hang_at: int | None = None,
        crash_at: int | None = None,
    ):
        self.default_backend = transcriber is None
        self.transcriber = transcriber or functools.partial(transcribe, model=MODEL)
        self.decode_timeout = decode_timeout
        self.start_timeout = start_timeout
        # simulated failures, for tests: they only happen once (cleared on the first restart)
        self.hang_at = _env_int("TELEPROMPTER_TEST_HANG") if hang_at is None else hang_at
        self.crash_at = _env_int("TELEPROMPTER_TEST_CRASH") if crash_at is None else crash_at
        self.proc: Any = None
        self.conn: Any = None
        self.ready = False
        self.unavailable = ""
        self.restarts = 0
        self.seq = 0
        self.lock = asyncio.Lock()
        self.starting: asyncio.Task | None = None
        self.closed = False

    @property
    def state(self) -> str:
        if self.unavailable:
            return "unavailable"
        if self.ready:
            return "ready"
        return "restarting" if self.restarts else "loading"

    def launch(self) -> asyncio.Task | None:
        """Starts the worker in the background (the page is served meanwhile)."""
        if self.default_backend and not whisper_available():
            self.unavailable = (
                "Local Whisper is not available on this computer (it needs a Mac with Apple Silicon). "
                "Auto and manual modes work; for voice mode, choose the Browser engine in the settings."
            )
            print(self.unavailable, flush=True)
            return None
        if not self.starting:
            self.starting = asyncio.create_task(self.start())
        return self.starting

    async def start(self) -> None:
        delay = 2.0
        try:
            while not self.closed:
                t0 = time.perf_counter()
                ctx = mp.get_context("spawn")
                parent, child = ctx.Pipe()
                proc = ctx.Process(
                    target=_worker,
                    args=(child, self.transcriber, self.hang_at, self.crash_at),
                    daemon=True,
                )
                proc.start()
                child.close()  # the worker holds the only other end: if it dies, poll() returns
                adopted = False
                try:
                    ok = await self._poll(parent, self.start_timeout)
                    if ok:
                        try:
                            parent.recv()
                        except (EOFError, OSError):
                            ok = False
                    if ok and not self.closed:
                        self.proc, self.conn, self.ready, adopted = proc, parent, True, True
                        print(f"Whisper ready ({time.perf_counter() - t0:.1f} s).", flush=True)
                        return
                finally:
                    if not adopted:  # failed, or cancelled by close(): never leave a worker behind
                        _kill(proc)
                        parent.close()
                if self.closed:
                    return
                print(f"Whisper did not start: retrying in {delay:.0f} s.", flush=True)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)
        finally:
            self.starting = None

    async def _poll(self, conn: Any, timeout: float) -> bool:
        """conn.poll(timeout) without blocking the event loop, in short slices: a thread that waits
        on a pipe cannot be interrupted, and Python waits for it before exiting. Another process
        (such as multiprocessing's resource tracker) may keep the pipe open after the worker is
        killed, so a long poll could hold up the server's exit for the whole timeout."""
        loop = asyncio.get_running_loop()
        deadline = time.monotonic() + timeout
        while not self.closed:
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            try:
                if await loop.run_in_executor(None, conn.poll, min(POLL_SLICE, left)):
                    return True
            except (EOFError, OSError):
                return True  # the other end is gone: recv() will say so
        return False

    def restart(self, why: str) -> None:
        if self.closed or (not self.ready and self.starting):
            return
        print(f"Whisper {why}: restarting.", flush=True)
        self.ready = False
        self.restarts += 1
        self.hang_at = self.crash_at = 0
        _kill(self.proc)
        self.proc = self.conn = None
        if not self.starting:
            self.starting = asyncio.create_task(self.start())

    async def decode(self, audio: np.ndarray, prompt: str) -> str | None:
        if not self.ready:
            return None
        loop = asyncio.get_running_loop()
        async with self.lock:
            if not self.ready:
                return None
            if not self.proc.is_alive():
                self.restart("stopped")
                return None
            conn = self.conn
            self.seq += 1
            seq = self.seq
            deadline = time.monotonic() + self.decode_timeout
            try:
                # send outside the event loop: a stuck process must not freeze it
                payload = (seq, audio.astype(np.float32).tobytes(), prompt)
                await asyncio.wait_for(loop.run_in_executor(None, conn.send, payload), self.decode_timeout)
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0 or not await self._poll(conn, left):
                        self.restart(f"has not answered for {self.decode_timeout:.0f} s")
                        return None
                    rseq, kind, val = conn.recv()
                    if rseq == seq:
                        break  # otherwise: answer to an abandoned request, drop it
            except (TimeoutError, EOFError, OSError):
                self.restart("crashed")
                return None
            if kind != "ok":
                print("Whisper error:", val, flush=True)
                return None
            return val

    async def close(self) -> None:
        self.closed = True
        self.ready = False
        if self.starting:
            self.starting.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self.starting
        _kill(self.proc)
        self.proc = self.conn = None


def _kill(proc) -> None:
    if proc is None:
        return
    try:
        proc.kill()
        # not proc.join(): it waits on a pipe that a child of the worker may still hold open.
        # is_alive() asks the system (waitpid) whether the process has ended.
        deadline = time.monotonic() + 2
        while proc.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
    except (OSError, ValueError, AttributeError):
        pass


# ---------------------------------------------------------------- audio files


def peak_rms(a: np.ndarray, frame: int = SR // 10) -> float:
    """Loudness (RMS) of the loudest 100 ms slice."""
    n = len(a) // frame
    if n == 0:
        return 0.0
    f = a[-n * frame :].reshape(n, frame).astype(np.float64)
    return float(np.sqrt((f * f).mean(axis=1)).max())


def safe_id(s: str) -> str:
    return "".join(c for c in s if c.isascii() and (c.isalnum() or c in "-_"))[:64] or "unnamed"


class Recorder:
    """WAV file of a rehearsal. Two tracks per rehearsal:
    - whisper-16k.wav: exactly what Whisper hears (mono, 16 kHz, 16-bit, after Chrome's processing)
    - mic-original.wav: the microphone as is, no processing at all, at its native rate, 24-bit."""

    def __init__(
        self,
        folder: pathlib.Path,
        rid: str,
        base: str = "whisper-16k",
        rate: int = SR,
        channels: int = 1,
        width: int = 2,
    ):
        d = folder / safe_id(rid)
        d.mkdir(parents=True, exist_ok=True)
        # after a reconnection during the same rehearsal: <base>-2.wav, <base>-3.wav…
        # (never overwrite what is already recorded)
        self.path, k = d / f"{base}.wav", 1
        while self.path.exists():
            k += 1
            self.path = d / f"{base}-{k}.wav"
        self.width = width
        self.channels = channels
        self.w = wave.open(str(self.path), "wb")  # noqa: SIM115 — closed in close()
        self.w.setnchannels(channels)
        self.w.setsampwidth(width)
        self.w.setframerate(rate)

    def write(self, a: np.ndarray) -> None:
        a = np.clip(np.nan_to_num(a), -1, 1)
        a = a[: len(a) - len(a) % self.channels]  # whole frames only
        if self.width == 3:  # 24-bit: the 3 low bytes of a 32-bit little-endian integer
            b = np.round(a * 8388607).astype("<i4").view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
        else:
            b = np.round(a * 32767).astype("<i2").tobytes()
        self.w.writeframes(b)

    def close(self) -> None:
        self.w.close()


def pcm(data: bytes) -> np.ndarray | None:
    """float32 samples from a WebSocket frame, or None if the frame is malformed."""
    if len(data) % 4:
        return None
    return np.frombuffer(data, np.float32)


# ---------------------------------------------------------------- web app

DATA = web.AppKey("data_dir", pathlib.Path)
DECODER = web.AppKey("decoder", Decoder)
# open WebSockets, closed on shutdown
SOCKETS: web.AppKey[weakref.WeakSet[web.WebSocketResponse]] = web.AppKey("sockets")


def _hostname(host: str) -> str:
    if host.startswith("["):
        return host.split("]", 1)[0] + "]"
    return host.rsplit(":", 1)[0]


@web.middleware
async def local_only(request: web.Request, handler):
    """Only this computer's own page may use the server.

    - Host header: blocks DNS rebinding (a website whose name points to 127.0.0.1).
    - Origin / Sec-Fetch-Site: blocks other websites (and other local servers) from posting
      settings, reading recordings or opening the microphone sockets."""
    if _hostname(request.host) not in LOCAL_HOSTS:
        raise web.HTTPForbidden(text="This server only answers on 127.0.0.1.")
    origin = request.headers.get("Origin")
    if origin is not None and origin != f"http://{request.host}":
        raise web.HTTPForbidden(text="Cross-origin request refused.")
    if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
        raise web.HTTPForbidden(text="Cross-site request refused.")
    return await handler(request)


def _write_json(path: pathlib.Path, data: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


async def _json_object(request: web.Request) -> dict:
    try:
        data = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise web.HTTPBadRequest(text="Invalid JSON.") from None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text="Expected a JSON object.")
    return data


NO_STORE = {"Cache-Control": "no-store"}


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(PAGE, headers=NO_STORE)


async def script_txt(request: web.Request) -> web.FileResponse:
    p = request.app[DATA] / "script.txt"
    if not p.is_file():
        p = ROOT / "script.txt"  # a new, empty data folder: the sample script
    if not p.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(p, headers={**NO_STORE, "Content-Type": "text/plain; charset=utf-8"})


async def health(request: web.Request) -> web.Response:
    d = request.app[DECODER]
    return web.json_response(
        {
            "ok": True,
            "version": __version__,
            "model": MODEL,
            "whisper": d.state,
            "whisper_ready": d.ready,
            "restarts": d.restarts,
        }
    )


async def get_rhythm(request: web.Request) -> web.StreamResponse:
    """Word-by-word rhythm measured on a rehearsal (start/end of each word), used by auto mode."""
    p = request.app[DATA] / "rhythm.json"
    if not p.is_file():
        return web.Response(status=204, headers=NO_STORE)  # none yet (not an error)
    return web.FileResponse(p, headers=NO_STORE)


async def get_settings(request: web.Request) -> web.Response:
    p = request.app[DATA] / "settings.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return web.json_response(data if isinstance(data, dict) else {}, headers=NO_STORE)


async def post_settings(request: web.Request) -> web.Response:
    _write_json(request.app[DATA] / "settings.json", await _json_object(request))
    return web.json_response({"ok": True})


async def post_rehearsal(request: web.Request) -> web.Response:
    data = await _json_object(request)
    d = request.app[DATA] / "rehearsals" / safe_id(str(data.get("id", "")))
    d.mkdir(parents=True, exist_ok=True)
    _write_json(d / "journal.json", data)
    return web.json_response({"ok": True, "dir": d.name})


async def list_rehearsals(request: web.Request) -> web.Response:
    out = []
    folder = request.app[DATA] / "rehearsals"
    if folder.is_dir():
        for d in sorted(folder.iterdir(), reverse=True):
            if d.is_dir():
                out.append(
                    {
                        "id": d.name,
                        "audio": sorted(p.name for p in d.glob("*.wav")),
                        "journal": (d / "journal.json").exists(),
                    }
                )
    return web.json_response(out, headers=NO_STORE)


async def rehearsal_audio(request: web.Request) -> web.FileResponse:
    name, rid = request.match_info["name"], request.match_info["rid"]
    ok_name = all(c.isascii() and (c.isalnum() or c in "-_.") for c in name)
    if not ok_name or not name.endswith(".wav") or ".." in name or rid != safe_id(rid):
        raise web.HTTPNotFound()
    p = request.app[DATA] / "rehearsals" / rid / name
    if not p.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(p)


def _query_int(request: web.Request, key: str, default: int, lo: int, hi: int) -> int:
    try:
        return min(max(int(request.query.get(key, str(default))), lo), hi)
    except ValueError:
        raise web.HTTPBadRequest(text=f"Invalid {key}.") from None


async def raw(request: web.Request) -> web.WebSocketResponse:
    """Original-microphone track: interleaved float32 PCM, at the mic's native rate and channel count."""
    rid = request.query.get("id", "")
    rate = _query_int(request, "sr", 48000, 8000, 192000)
    channels = _query_int(request, "ch", 1, 1, 8)
    ws = web.WebSocketResponse(max_msg_size=4 * 2**20, heartbeat=20)
    await ws.prepare(request)
    request.app[SOCKETS].add(ws)
    rec = Recorder(request.app[DATA] / "rehearsals", rid, "mic-original", rate, channels, 3)
    print(f"Recording: {rec.path.parent.name}/{rec.path.name} ({rate} Hz, {channels} channel(s), 24-bit)", flush=True)
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY and (a := pcm(msg.data)) is not None:
                rec.write(a)
    finally:
        rec.close()
    return ws


def _status_text(d: Decoder) -> str:
    if d.unavailable:
        return d.unavailable
    if d.state == "restarting":
        return "Whisper is restarting…"
    if d.default_backend and not model_cached():
        return "Whisper is downloading (first launch, about 1.6 GB)…"
    return "Whisper is loading…"


async def asr(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(max_msg_size=4 * 2**20, heartbeat=20)
    await ws.prepare(request)
    request.app[SOCKETS].add(ws)
    dec = request.app[DECODER]
    folder = request.app[DATA] / "rehearsals"
    st: dict[str, Any] = {
        "buf": np.zeros(0, np.float32),
        "total": 0,
        "done": 0,
        "prompt": "",
        "vad": 0.01,
        "window": 5.0,
        "rec": None,
        "status": "",
    }

    async def status(text: str) -> None:
        if text != st["status"] and not ws.closed:
            st["status"] = text
            await ws.send_json({"type": "status", "text": text})

    async def decoder() -> None:
        while not ws.closed:
            try:
                await asyncio.sleep(0.04)
                if st["total"] - st["done"] < int(0.22 * SR):
                    continue
                end = st["total"]
                # keep decoding for 1.5 s after speech ends, to confirm the last words
                if peak_rms(st["buf"][-int(1.5 * SR) :]) < st["vad"]:
                    st["done"] = end
                    continue
                if not dec.ready:
                    st["done"] = end
                    await status(_status_text(dec))
                    await asyncio.sleep(0.2)
                    continue
                audio = st["buf"][-int(st["window"] * SR) :].copy()
                t0 = time.perf_counter()
                text = await dec.decode(audio, st["prompt"])
                st["done"] = end
                if text is None:
                    await status(_status_text(dec))
                    await asyncio.sleep(0.2)
                    continue
                st["status"] = ""
                if not ws.closed:
                    await ws.send_json({"type": "hyp", "text": text, "lat": round(time.perf_counter() - t0, 3)})
            except asyncio.CancelledError:
                raise
            except Exception:
                traceback.print_exc()
                await asyncio.sleep(0.5)

    def on_text(data: str) -> dict | None:
        try:
            m = json.loads(data)
        except ValueError:
            return None
        if not isinstance(m, dict):
            return None
        try:
            if m.get("type") == "config":
                st["vad"] = min(1.0, max(0.0, float(m.get("vad", st["vad"]))))
                st["window"] = min(8.0, max(2.0, float(m.get("window", st["window"]))))
            elif m.get("type") == "prompt":
                st["prompt"] = str(m.get("text", ""))[-600:]
            elif m.get("type") == "record":
                if st["rec"]:
                    st["rec"].close()
                    st["rec"] = None
                if isinstance(m.get("id"), str) and m["id"]:
                    st["rec"] = Recorder(folder, m["id"])
                    return {"type": "recording", "path": f"{st['rec'].path.parent.name}/{st['rec'].path.name}"}
        except (TypeError, ValueError):
            return None
        return None

    task = asyncio.create_task(decoder())
    try:
        if not dec.ready:
            await status(_status_text(dec))
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                a = pcm(msg.data)
                if a is None:
                    continue
                st["buf"] = np.concatenate([st["buf"][-int(8 * SR) :], a])
                st["total"] += len(a)
                if st["rec"]:
                    st["rec"].write(a)
            elif msg.type == WSMsgType.TEXT:
                reply = on_text(msg.data)
                if reply:
                    await ws.send_json(reply)
    finally:
        task.cancel()
        if st["rec"]:
            st["rec"].close()
    return ws


def make_app(
    data_dir: pathlib.Path = ROOT,
    decoder: Decoder | None = None,
    *,
    warm: bool = True,
    max_body: int = 64 * 2**20,
) -> web.Application:
    """data_dir holds script.txt, settings.json, rhythm.json and rehearsals/."""
    app = web.Application(client_max_size=max_body, middlewares=[local_only])
    app[DATA] = pathlib.Path(data_dir)
    app[DECODER] = decoder or Decoder()
    app[SOCKETS] = weakref.WeakSet[web.WebSocketResponse]()
    r = app.router
    r.add_get("/", index)
    r.add_get("/teleprompter.html", index)
    r.add_get("/script.txt", script_txt)
    r.add_get("/asr", asr)
    r.add_get("/raw", raw)
    r.add_get("/api/health", health)
    r.add_get("/api/settings", get_settings)
    r.add_post("/api/settings", post_settings)
    r.add_get("/api/rhythm", get_rhythm)
    r.add_post("/api/rehearsal", post_rehearsal)
    r.add_get("/api/rehearsals", list_rehearsals)
    r.add_get("/api/rehearsals/{rid}/{name}", rehearsal_audio)

    async def startup(app: web.Application) -> None:
        if warm:
            print(f"Loading {MODEL}…", flush=True)
            app[DECODER].launch()

    async def shutdown(app: web.Application) -> None:
        # the page keeps its WebSockets open: close them, or stopping would wait for them
        sockets = app[SOCKETS]
        for ws in list(sockets):
            await ws.close(code=WSCloseCode.GOING_AWAY, message=b"Server shutdown")

    async def cleanup(app: web.Application) -> None:
        await app[DECODER].close()

    app.on_startup.append(startup)
    app.on_shutdown.append(shutdown)
    app.on_cleanup.append(cleanup)
    return app


def open_browser(url: str) -> None:
    chrome = "/Applications/Google Chrome.app"
    if sys.platform == "darwin" and pathlib.Path(chrome).exists():
        subprocess.Popen(["open", "-a", chrome, url])
    else:
        webbrowser.open(url)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Local teleprompter with Whisper voice tracking.")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--open", action="store_true", help="open the teleprompter in Chrome")
    ap.add_argument(
        "--data-dir",
        type=pathlib.Path,
        default=pathlib.Path(os.environ.get("TELEPROMPTER_DATA_DIR", ROOT)),
        help="folder with script.txt, settings.json, rhythm.json and rehearsals/ (default: next to server.py)",
    )
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    if model_cached():  # model already downloaded: no network access at all
        os.environ.setdefault("HF_HUB_OFFLINE", "1")
    data_dir = args.data_dir.expanduser().resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    app = make_app(data_dir)
    url = f"http://127.0.0.1:{args.port}/"
    if args.open:

        async def _open(_app: web.Application) -> None:
            open_browser(url)

        app.on_startup.append(_open)
    print(f"Teleprompter: {url}\nTo stop it: close this window (or Ctrl+C).", flush=True)
    web.run_app(app, host="127.0.0.1", port=args.port, print=None)


if __name__ == "__main__":
    main()
