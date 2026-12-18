"""teleprompter.html in headless Chromium (Playwright), against the real server with a fake
speech recognizer and a fake microphone (a steady tone, loud enough to count as speech)."""

from __future__ import annotations

import json
import pathlib
import random
import time

import pytest

import make_rhythm as mr
import server
from conftest import REPO, tone_wav
from fakes import FakeDecoder, ScriptReader

sync_api = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.browser

SAMPLE = (REPO / "script.txt").read_text(encoding="utf-8")
WORDS = mr.script_words(SAMPLE)
N = len(WORDS)


@pytest.fixture(scope="module")  # not "session": Playwright's sync API would block later asyncio tests
def browser(tmp_path_factory):
    tone = tone_wav(tmp_path_factory.mktemp("audio") / "tone.wav", seconds=4)
    with sync_api.sync_playwright() as p:
        b = launch(p, tone)
        yield b
        b.close()


def launch(p, audio: pathlib.Path):
    """Playwright's Chromium, or else Google Chrome, with a fake microphone playing `audio`."""
    args = [
        "--use-fake-device-for-media-stream",
        "--use-fake-ui-for-media-stream",
        f"--use-file-for-fake-audio-capture={audio}",
        "--autoplay-policy=no-user-gesture-required",
    ]
    errors = []
    for channel in (None, "chrome"):
        try:
            return p.chromium.launch(args=args, channel=channel)
        except sync_api.Error as e:
            errors.append(str(e).splitlines()[0])
    pytest.skip(f"no browser: run `uv run playwright install chromium` ({'; '.join(errors)})")


class Pages:
    """Opens pages in fresh browser contexts, and fails the test on any page error."""

    def __init__(self, browser):
        self.browser = browser
        self.contexts = []
        self.errors: list[str] = []

    def context(self, seen_help: bool = True):
        ctx = self.browser.new_context(permissions=["microphone"], viewport={"width": 1280, "height": 800})
        if seen_help:
            ctx.add_init_script(
                "try { localStorage.setItem('teleprompter.seenHelp', '1');"
                " localStorage.setItem('teleprompter.seenDispHint', '1'); } catch {}"
            )
        self.contexts.append(ctx)
        return ctx

    def open(self, url: str, ctx=None, ready: bool = True):
        page = (ctx or self.context()).new_page()
        page.on("console", lambda m: m.type == "error" and self.errors.append(f"console: {m.text}"))
        page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        page.goto(url)
        if ready:
            page.wait_for_function("typeof WORDS !== 'undefined' && document.querySelector('#panel h1') !== null")
        return page

    def close(self):
        for c in self.contexts:
            c.close()


@pytest.fixture
def pages(browser, live):  # needs `live`: pages close before their server stops
    p = Pages(browser)
    yield p
    p.close()
    assert p.errors == []


@pytest.fixture
def srv(live):
    return live()


def hud(page, sel: str, text: str):
    page.wait_for_function("([s, t]) => document.querySelector(s).textContent.includes(t)", arg=[sel, text])


# ---------------------------------------------------------------- loading


def test_loads_clean(pages, srv):
    page = pages.open(srv.url)
    assert page.title() == "Teleprompter"
    assert page.evaluate("WORDS.length") == N
    assert page.evaluate("WORDS.map(w => w.text)") == WORDS
    assert page.evaluate("PASSAGES.map(p => p.n)") == [1, 2, 3, 4, 5]
    assert page.evaluate("VERSION") == server.__version__
    assert page.evaluate("[S.mode, HAS_SERVER, VIEW]") == ["auto", True, "main"]
    hud(page, "#hPass", "Slide 1/5")
    hud(page, "#hMode", "AUTO")
    assert f"v{server.__version__}" in page.inner_text("#panel h1")


def test_first_visit_shows_help(pages, srv):
    page = pages.open(srv.url, pages.context(seen_help=False))
    assert page.is_visible("#help")
    page.keyboard.press("x")
    assert not page.is_visible("#help")
    page.reload()
    page.wait_for_function("typeof WORDS !== 'undefined'")
    assert not page.is_visible("#help")


def test_without_server(pages):
    page = pages.open((REPO / "teleprompter.html").as_uri())
    assert page.evaluate("HAS_SERVER") is False
    assert page.evaluate("WORDS.map(w => w.text)") == WORDS  # the embedded copy of the sample
    page.keyboard.press("3")  # voice mode cannot work without the server: says so, no crash
    page.wait_for_function("st.voiceMsg.includes('no server')")
    page.keyboard.press("2")
    page.keyboard.press("Space")
    page.wait_for_function("st.prog > startProg() + 1")


def test_server_script_is_used(pages, srv, data_dir):
    (data_dir / "script.txt").write_text("Only three words.", encoding="utf-8")
    page = pages.open(srv.url)
    assert page.evaluate("WORDS.map(w => w.text)") == ["Only", "three", "words."]


DROP = """
async ([name, type, text]) => {
  const dt = new DataTransfer();
  dt.items.add(new File([text], name, { type }));
  window.dispatchEvent(new DragEvent('dragenter', { dataTransfer: dt, cancelable: true }));
  const shown = document.querySelector('#drop').classList.contains('on');
  window.dispatchEvent(new DragEvent('drop', { dataTransfer: dt, cancelable: true }));
  await new Promise(r => setTimeout(r, 100));
  return shown;
}
"""


def test_drop_a_script_file(pages, srv):
    page = pages.open(srv.url)
    assert page.evaluate(DROP, ["talk.txt", "text/plain", "Dropped words here.\n\n>>> CLICK 2 · B\n\nMore."]) is True
    assert not page.is_visible("#drop")
    assert page.evaluate("WORDS.map(w => w.text)") == ["Dropped", "words", "here.", "More."]
    page.reload()  # kept in the browser, like a script loaded from the settings
    page.wait_for_function("typeof WORDS !== 'undefined' && WORDS.length === 4")
    page.evaluate(DROP, ["photo.png", "image/png", "not text"])  # refused, the script stays
    page.wait_for_function("document.querySelector('#toast').textContent.includes('Not a text file')")
    assert page.evaluate("WORDS.length") == 4


def test_progress_bar(pages, srv):
    page = pages.open(srv.url)
    page.keyboard.press("1")
    assert page.evaluate("parseFloat(document.querySelector('#prog i').style.width || '0')") < 5
    page.evaluate("jumpTo(ITEMS.length - 1)")
    page.wait_for_function("parseFloat(document.querySelector('#prog i').style.width) > 95")


# ---------------------------------------------------------------- the same words as make_rhythm.py


def fuzz_scripts(n: int, seed: int = 1234) -> list[str]:
    bits = [
        "a", "Hello", "world.", " ", "  ", "\t", "\n", "\n", "\r\n", "\r", "#", "*", "**", "[", "]", ">>>", "▶",
        "CLICK", "click", "Click", "2", "17", "→", "·", ":", "—", "-", "---", " ", " ", " ",
        "﻿", "\x1c", "\u200b", "é", "'", ".", "…", "[VIDEO]", "[PAUSE 2 s]", "K", "K",
    ]  # fmt: skip
    rng = random.Random(seed)
    return ["".join(rng.choice(bits) for _ in range(rng.randint(0, 40))) for _ in range(n)]


def test_same_words_as_python(pages, srv):
    cases = [
        SAMPLE,
        "# comment\n---\n>>> CLICK\n>>> CLICK 2 · x\n**bold**\n*cue*\n*a]b*\nx [c] y\n▶ click → 3: z",
        "﻿BOM first\r\nold\rmac\n nbsp em\x1cfs",
        ">>> KLICK 2\n>>> CLICK 3\n>>> CLICK ٣",  # Kelvin sign, Arabic-Indic digit
        "[a b]\n*x y*\n**p q**",
        *fuzz_scripts(400),
    ]
    page_words = pages.open(srv.url).evaluate(
        "txts => txts.map(t => { build(t); return WORDS.map(w => w.text); })", cases
    )
    assert len(page_words) == len(cases)
    for txt, words in zip(cases, page_words, strict=True):
        assert words == mr.script_words(txt), repr(txt)


# ---------------------------------------------------------------- text tools


def test_tokens(pages, srv):
    page = pages.open(srv.url)
    assert page.evaluate("""tokens("It's 25 o'clock — can't stop, we're 'here' I’m")""") == [
        "it", "is", "twenty", "five", "oclock", "can", "not", "stop", "we", "are", "here", "i", "am",
    ]  # fmt: skip
    assert page.evaluate("tokens('')") == []
    assert page.evaluate("tokens('3,000 people, 12,5 and 1,234,567 in 1969')") == [
        "three", "thousand", "people", "twelve", "five", "and", "1234567",  # too big to spell: kept as is
        "in", "one", "thousand", "nine", "hundred", "sixty", "nine",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("n", "words"),
    [
        (0, "zero"),
        (7, "seven"),
        (13, "thirteen"),
        (20, "twenty"),
        (21, "twenty one"),
        (100, "one hundred"),
        (101, "one hundred one"),
        (999, "nine hundred ninety nine"),
        (1000, "one thousand"),
        (1234, "one thousand two hundred thirty four"),
        (99999, "ninety nine thousand nine hundred ninety nine"),
        (100000, "100000"),
    ],
)
def test_num_words(pages, srv, n, words):
    assert pages.open(srv.url).evaluate("n => numWords(n)", n) == words


def test_similarity(pages, srv):
    page = pages.open(srv.url)
    assert page.evaluate("lev('kitten', 'sitting')") == 3
    assert page.evaluate("sim('robot', 'robot')") == 1
    assert page.evaluate("sim('robot', 'robots')") == 0.85
    assert page.evaluate("sim('running', 'runnign')") == 0.7
    assert page.evaluate("sim('balance', 'balancing')") == 0.6  # same start
    assert page.evaluate("sim('the', 'tha')") == 0  # short words must match exactly
    assert page.evaluate("sim('simulation', 'cucumber')") == 0


def test_aliases_and_holds(pages, srv):
    page = pages.open(srv.url)
    page.evaluate("S.aliases = 'gee one = g1\\nbad line\\n = x\\nmoney=morning'; compileAliases()")
    assert page.evaluate("tokens('Gee-one said good money')") == ["g1", "said", "good", "morning"]
    holds = page.evaluate(
        "['VIDEO — demo', 'PAUSE 3 s', 'PAUSE 3–4 s', 'PAUSE 2,5 s', 'PAUSE', 'PAUSE — long', 'PERFORM the move',"
        " 'APPLAUSE', 'PUSH', 'laugh'].map(holdDefault)"
    )
    assert holds == [7, 3, 3.5, 2.5, 1.5, 3, 4, -1, 2, 0]


# ---------------------------------------------------------------- voice tracking (alignment)


def windows(words: list[str], step: int = 2, size: int = 10) -> list[str]:
    """What Whisper keeps sending while someone reads `words`: the last few seconds, again and again."""
    return [" ".join(words[max(0, n - size) : n]) for n in range(step, len(words) + step, step)]


FEED = """hyps => { const out = []; for (const h of hyps) { onHyp(h); out.push(st.voiceWord); } return out; }"""


def voice_page(pages, srv, script: str | None = None):
    page = pages.open(srv.url)
    if script is not None:
        page.evaluate("t => setScript(t, false)", script)
    page.evaluate("S.mode = 'voice'; st.paused = false; jumpTo(startProg(), true); st.lastUpd = performance.now()")
    return page


def test_follows_reading(pages, srv):
    page = voice_page(pages, srv)
    trace = page.evaluate(FEED, windows(WORDS))
    assert trace[-1] == N - 1
    assert trace == sorted(trace)  # never moves backwards
    assert page.evaluate("st.prog") >= page.evaluate(f"WORDS[{N - 1}].item")


def test_whisper_hallucinations_do_not_move_the_text(pages, srv):
    """Whisper writes "Thank you." or caption credits on noise (found by the field tests: a beep
    before the talk made the text jump to the "Thank you" of the first line)."""
    script = "Good evening, everyone. Thank you for coming.\nLet us begin with a story.\nThank you."
    page = voice_page(pages, srv, script)
    noise = [
        "Thank you.",
        "Thank you.",
        "Closed Captioning by Kris Brandhagen.com",
        "Thanks for watching!",
        "Subtitles by the Amara.org community",
        "Thank you very much.",
    ]
    assert page.evaluate(FEED, noise)[-1] == -1
    trace = page.evaluate(
        FEED,
        [
            "Good evening, everyone.",
            "everyone. Thank you for coming.",
            "Thank you for coming. Let us begin",
            "Let us begin with a story.",
        ],
    )
    assert trace[-1] == 12
    assert page.evaluate(FEED, ["Thank you."])[-1] == 14  # the real "Thank you." at the end is followed
    page.evaluate("S.mode = 'voice'; jumpTo(startProg(), true)")
    # credits mixed with real speech: the speech still counts
    assert page.evaluate(FEED, ["Subtitles by the Amara.org community Good evening, everyone. Thank you"])[-1] == 4


def test_repeated_phrase_does_not_jump_ahead(pages, srv):
    """Whisper re-sends the sentence already said; when its last words also appear just ahead
    ("the hard part. The hard part"), the text must wait (found by the field tests)."""
    script = "She told me the light was never the hard part. The hard part was staying awake."
    #          0    1   2  3    4    5   6     7   8    9     10  11   12   13  14      15
    page = voice_page(pages, srv, script)
    heard = [  # what Whisper sent, word for word, in the field test
        "She told me the light was never",
        "She told me the light was never the hard part.",
        "She told me the light was never the hard part.",
        "the light was never the hard part.",
        "the light was never the hard part.",
    ]
    trace = page.evaluate(FEED, heard)
    assert max(trace) == 9  # "part." — never the second "part" (12) before it is said
    trace = page.evaluate(FEED, ["never the hard part. The hard part was", "The hard part was staying awake."])
    assert trace == [13, 15]


def test_follows_messy_transcripts(pages, srv):
    """Whisper's own spelling: other punctuation and case, digits, contractions spelled out."""
    script = "It's 1969 and we're about to land. Nobody knows if it'll work.\nWe can't fail now."
    page = voice_page(pages, srv, script)
    heard = "it is nineteen sixty-nine, and we are about to land nobody knows if it will work we cannot fail now"
    trace = page.evaluate(FEED, windows(heard.split(), 3, 12))
    assert trace[-1] == len(mr.script_words(script)) - 1


def test_catches_up_after_a_skipped_sentence(pages, srv):
    page = voice_page(pages, srv)
    lines = [line for kind, line in mr.script_lines(SAMPLE) if kind == "text"]
    said = " ".join([lines[0], *lines[2:]]).split()  # the 2nd sentence is skipped
    trace = page.evaluate(FEED, windows(said))
    assert trace[-1] == N - 1
    third_line_end = len((lines[0] + " " + lines[1] + " " + lines[2]).split()) - 1
    after_third = len(lines[0].split()) + len(lines[2].split())  # spoken words up to the end of line 3
    assert trace[after_third // 2 - 1] >= third_line_end - 2  # caught up by the end of that sentence


def test_ignores_repeats_and_improvisation(pages, srv):
    page = voice_page(pages, srv)
    trace = page.evaluate(FEED, windows(WORDS[:40]))
    at = trace[-1]
    assert at >= 37
    off_script = "banana republic quantum giraffe tomorrow evening seventeen purple elephants dancing slowly"
    repeats = windows(WORDS[:20]) + windows(off_script.split()) + [" ".join(WORDS[10:25])]
    assert set(page.evaluate(FEED, repeats)) == {at}


def test_aliases_in_voice_mode(pages, srv):
    page = voice_page(pages, srv, "Our robot G1 can walk.")
    page.evaluate("setK('aliases', 'gee one = g1')")
    page.evaluate("S.mode = 'voice'; jumpTo(startProg(), true)")
    assert page.evaluate(FEED, ["our robot gee one can walk"])[-1] == 4


def pseudo_words(n: int, seed: int = 7) -> list[str]:
    """Made-up words, none close to another (the tracker forgives small spelling differences)."""
    rng = random.Random(seed)
    words: list[str] = []
    prefixes: set[str] = set()
    while len(words) < n:
        w = "".join(rng.choice("bcdfgklmnprstvz") + rng.choice("aeiou") for _ in range(4))
        if w[:5] not in prefixes:
            prefixes.add(w[:5])
            words.append(w)
    return words


def test_recovers_when_lost(pages, srv):
    words = pseudo_words(400)
    script = "\n".join(" ".join(words[i : i + 10]) + "." for i in range(0, 400, 10))
    page = voice_page(pages, srv, script)
    far = " ".join(words[250:262])
    assert page.evaluate(FEED, [far]) == [-1]  # far ahead: not trusted at once
    page.evaluate("st.lastUpd = performance.now() - 5000")  # nothing recognised for 5 s
    assert page.evaluate(FEED, [far]) == [261]  # wider, stricter search
    assert page.evaluate(FEED, [" ".join(words[262:270])]) == [269]


def test_voice_paused_and_other_modes_ignore_speech(pages, srv):
    page = voice_page(pages, srv)
    page.evaluate("st.paused = true")
    assert page.evaluate(FEED, windows(WORDS[:12])) == [-1] * 6
    page.evaluate("st.paused = false; S.mode = 'auto'")
    assert page.evaluate(FEED, windows(WORDS[:12])) == [-1] * 6
    assert page.evaluate("st.lastHeard") == " ".join(WORDS[2:12])


# ---------------------------------------------------------------- auto mode

RUN = """([dt, maxT]) => {
  inactive = true;  // stop the page's own clock: this loop drives the teleprompter
  S.mode = 'auto'; jumpTo(startProg(), true); st.playing = true;
  let t = 0; const holds = [];
  while (st.playing && t < maxT) {
    tickAuto(dt); t += dt;
    if (st.holdLeft > 0 && (!holds.length || holds[holds.length - 1][0] !== st.holdItem))
      holds.push([st.holdItem, st.holdLeft]);
    if (!isFinite(st.holdLeft)) break;
  }
  return { t, holds, prog: st.prog, playing: st.playing, n: ITEMS.length };
}"""


def test_auto_mode_timing_matches_estimate(pages, srv):
    page = pages.open(srv.url)
    est = page.evaluate("estimate(startProg())")
    r = page.evaluate(RUN, [0.01, 600])
    assert not r["playing"]
    assert r["prog"] == r["n"] - 1
    assert r["t"] == pytest.approx(est, rel=0.01)
    held = [h for _, h in r["holds"]]
    assert held[:2] == [pytest.approx(0.8, abs=0.02), pytest.approx(0.8, abs=0.02)]  # clicks
    assert pytest.approx(7, abs=0.02) in held  # [VIDEO]
    assert pytest.approx(3, abs=0.02) in held  # [PAUSE 3 s]


def test_auto_mode_waits_for_applause(pages, srv):
    page = pages.open(srv.url)
    page.evaluate("setScript('One two three.\\n[APPLAUSE]\\nFour five.', false)")
    r = page.evaluate(RUN, [0.02, 60])
    assert r["holds"][-1][1] is None or r["holds"][-1][1] > 1e9  # Infinity: waits for Space
    page.evaluate("togglePlay()")  # Space
    assert page.evaluate("st.holdLeft === 0 && st.playing")
    page.evaluate("for (let i = 0; i < 500 && st.playing; i++) tickAuto(0.02)")
    assert page.evaluate("st.prog === ITEMS.length - 1 && !st.playing")


def test_speed_settings(pages, srv):
    page = pages.open(srv.url)
    base = page.evaluate("estimate(startProg())")
    page.evaluate("S.factor = 2")
    assert page.evaluate("estimate(startProg())") < base
    page.evaluate("S.factor = 1; S.wpmByPassage[1] = 95")
    assert page.evaluate("wpmFor(1)") == 95
    assert page.evaluate("estimate(startProg())") > base
    page.evaluate("S.holds[ITEMS.find(i => i.type === 'cue').key] = 0.5")
    assert page.evaluate("holdOf(ITEMS.findIndex(i => i.type === 'cue'))") == 0.5


# ---------------------------------------------------------------- rhythm profile (rhythm.json)


def rhythm(n: int, rid: str = "r1", step: float = 0.4) -> dict:
    return {"id": rid, "label": "Test run", "s": [i * step for i in range(n)], "e": [i * step + 0.3 for i in range(n)]}


def test_rhythm_profile_applied(pages, srv, data_dir):
    (data_dir / "rhythm.json").write_text(json.dumps(rhythm(N)), encoding="utf-8")
    page = pages.open(srv.url)
    page.wait_for_function("S.profileId === 'r1'")
    assert page.evaluate("hasProfile() && S.useProfile")
    assert page.evaluate("S.profile.wordDur[0]") == pytest.approx(0.4)
    assert page.evaluate("Math.round(wpmFor(0))") == 150  # one word every 0.4 s
    page.reload()
    page.wait_for_function("typeof WORDS !== 'undefined' && WORDS.length > 0")
    assert page.evaluate("S.profileId") == "r1"  # applied once, kept


def test_rhythm_profile_for_another_script(pages, srv, data_dir):
    (data_dir / "rhythm.json").write_text(json.dumps(rhythm(10)), encoding="utf-8")
    page = pages.open(srv.url)
    page.wait_for_function("document.querySelector('#toast').textContent.includes('does not match')")
    assert page.evaluate("hasProfile()") is False


# ---------------------------------------------------------------- keyboard


def test_keyboard(pages, srv):
    page = pages.open(srv.url)
    kb = page.keyboard
    kb.press("1")
    hud(page, "#hMode", "MANUAL")
    kb.press("ArrowRight")
    hud(page, "#hPass", "Slide 2/5 · First slide")
    kb.press("ArrowRight")
    hud(page, "#hPass", "Slide 3/5")
    kb.press("ArrowLeft")  # at the start of a passage: back to the previous one
    hud(page, "#hPass", "Slide 2/5")
    kb.press("Home")
    hud(page, "#hPass", "Slide 1/5")
    kb.press("ArrowDown")
    assert page.evaluate("st.prog") > page.evaluate("startProg()")
    kb.press("+")
    assert page.evaluate("S.fontSize") == 79
    kb.press("-")
    kb.press("-")
    assert page.evaluate("S.fontSize") == 71
    kb.press("m")
    assert page.evaluate("getComputedStyle(stageEl).transform") == "matrix(-1, 0, 0, 1, 0, 0)"
    kb.press("Shift+M")
    assert page.evaluate("getComputedStyle(stageEl).transform") == "matrix(-1, 0, 0, -1, 0, 0)"
    kb.press("h")
    assert page.evaluate("document.body.classList.contains('nohud')")
    kb.press("h")
    kb.press("?")
    assert page.is_visible("#help")
    kb.press("Escape")
    assert not page.is_visible("#help")
    kb.press("s")
    page.wait_for_function("document.querySelector('#panel').classList.contains('on')")
    kb.press("Escape")
    page.wait_for_function("!document.querySelector('#panel').classList.contains('on')")
    kb.press("Space")  # in manual mode: switches to auto and starts
    hud(page, "#hMode", "AUTO")
    assert page.evaluate("st.playing")
    kb.press("ArrowUp")
    assert page.evaluate("S.factor") == pytest.approx(1.05)
    kb.press("Shift+ArrowDown")
    assert page.evaluate("Object.values(S.wpmByPassage)") == [185]
    kb.press("Space")
    assert page.evaluate("st.playing") is False
    kb.press("t")
    assert page.evaluate("st.timerAcc") == 0


def test_click_on_a_word(pages, srv):
    page = pages.open(srv.url)
    page.keyboard.press("1")
    page.dispatch_event("#text .w[data-w='20']", "click")
    assert page.evaluate("wordBefore(st.prog + 1e-6)") == 19
    page.wait_for_function("document.querySelector('#toast').textContent.includes('Resume at')")


def test_wheel(pages, srv):
    page = pages.open(srv.url)
    page.keyboard.press("1")
    page.mouse.move(600, 400)
    page.mouse.wheel(0, 400)
    page.wait_for_function("st.prog > startProg() + 3")


def test_settings_panel(pages, srv):
    page = pages.open(srv.url)
    page.keyboard.press("s")
    page.select_option("[data-k=theme]", "white")
    assert page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--bg')") == "#fbfaf7"
    page.check("[data-k=showCues]")
    assert page.evaluate("document.body.classList.contains('nocues')") is False
    page.fill("#scriptBox", "Brand new text.\n>>> CLICK 2 · Next\nMore.")
    page.click("[data-act=applyScript]")
    assert page.evaluate("WORDS.map(w => w.text)") == ["Brand", "new", "text.", "More."]
    page.reload()
    page.wait_for_function("typeof WORDS !== 'undefined' && WORDS.length === 4")  # the custom script is kept
    page.keyboard.press("s")
    page.click("[data-act=resetScript]")
    page.wait_for_function(f"WORDS.length === {N}")


# ---------------------------------------------------------------- settings: saved, and checked


def test_settings_saved_on_server(pages, srv, data_dir):
    page = pages.open(srv.url)
    page.keyboard.press("+")
    t0 = time.monotonic()
    while not (data_dir / "settings.json").exists():
        assert time.monotonic() - t0 < 5
        time.sleep(0.05)
    assert json.loads((data_dir / "settings.json").read_text(encoding="utf-8"))["fontSize"] == 79
    fresh = pages.open(srv.url)  # a new browser profile: the settings come from the server
    assert fresh.evaluate("S.fontSize") == 79


def test_bad_settings_are_ignored(pages, srv, data_dir):
    bad = {
        "fontSize": '"><img src=x onerror="window.pwned=1">',
        "theme": "evil",
        "mode": "voice2",
        "dimLevel": None,
        "wpm": "190",
        "holds": {"a": "x", "b": 2},
        "wpmByPassage": [1, 2],
        "aliases": "<b>ok</b>",
        "profile": {"wordDur": ["x"]},
        "unknown": 1,
    }
    (data_dir / "settings.json").write_text(json.dumps(bad), encoding="utf-8")
    page = pages.open(srv.url)
    page.keyboard.press("s")
    s = page.evaluate("S")
    assert (s["fontSize"], s["theme"], s["mode"], s["dimLevel"], s["wpm"]) == (75, "black", "auto", 0.3, 190)
    assert s["holds"] == {"b": 2}
    assert s["wpmByPassage"] == {}
    assert s["aliases"] == "<b>ok</b>"  # text: kept, and shown escaped
    assert "profile" not in s
    assert "unknown" not in s
    assert page.evaluate("window.pwned") is None
    assert page.query_selector("#panel img") is None
    assert page.query_selector("#panel b:text-is('ok')") is None


def test_sanitize(pages, srv):
    page = pages.open(srv.url)
    out = page.evaluate("""sanitize({fontSize: 80, wpm: NaN, align: 'center', engine: 'browser', pageKeys: 'x',
        useProfile: 'yes', profileId: 5, passageScale: {1: 1.2, 2: 'a'}, _mirrorDefault: 1, _hudOn: true,
        profile: {id: 3, wordDur: [0.3, 0.4], src: {s: [0, 1], e: [0.5]}}})""")
    assert out == {
        "fontSize": 80,
        "align": "center",
        "engine": "browser",
        "passageScale": {"1": 1.2},
        "_mirrorDefault": 1,
        "_hudOn": True,
        "profile": {"id": "3", "label": "", "wordDur": [0.3, 0.4], "src": None},
    }
    assert page.evaluate("sanitize(null)") == {}
    assert page.evaluate("sanitize([1])") == {}
    assert page.evaluate("withDefaults({}).holds !== DEFAULTS.holds")


SANITIZE_FUZZ = """
n => {
  let seed = 12345; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  const pick = a => a[Math.floor(rnd() * a.length)];
  const junk = d => {
    const k = Math.floor(rnd() * (d < 2 ? 9 : 6));
    if (k === 0) return null;
    if (k === 1) return rnd() < 0.5;
    if (k === 2) return pick([NaN, Infinity, -Infinity, -0, 1e308, -5, 0.5, 9999]);
    const strs = ['', 'center', 'browser', '<img src=x onerror="window.pwned=1">', 'é✓', 'x'.repeat(3000)];
    if (k === 3 || k === 4) return pick(strs);
    if (k === 5) return undefined;
    if (k === 6) return Array.from({ length: Math.floor(rnd() * 4) }, () => junk(d + 1));
    const o = {};
    for (let i = 0; i < 4; i++) o[pick(['1', '2', 'id', 'wordDur', 'src', 'label', 's'])] = junk(d + 1);
    return o;
  };
  const keys = [...Object.keys(DEFAULTS), 'profile', 'passageScale', '__proto__', 'constructor', 'bogus'];
  const bad = [];
  for (let i = 0; i < n; i++) {
    const o = {}; for (const k of keys) if (rnd() < 0.5) o[k] = junk(0);
    let out;
    try { out = withDefaults(o); } catch (e) { bad.push('throws: ' + e); continue; }
    for (const k of Object.keys(DEFAULTS)) {
      const d = DEFAULTS[k], v = out[k];
      if (typeof d === 'number' && !(typeof v === 'number' && isFinite(v))) bad.push(k + ' = ' + v);
      else if (typeof d !== 'number' && d !== null && typeof v !== typeof d) bad.push(k + ': ' + typeof v);
    }
    if (Object.prototype.polluted) bad.push('prototype polluted');
    if (i % 25 === 0) { S = out; applyLook(); renderPanel(); }
  }
  S = withDefaults(); applyLook(); renderPanel();
  return { bad: bad.slice(0, 10), pwned: !!window.pwned, imgs: document.querySelectorAll('#panel img').length };
}
"""


def test_settings_fuzz(pages, srv):
    """Hundreds of random, hostile settings objects: always valid settings, no HTML injected."""
    page = pages.open(srv.url)
    page.keyboard.press("s")
    out = page.evaluate(SANITIZE_FUZZ, 400)
    page.wait_for_timeout(200)
    assert out == {"bad": [], "pwned": False, "imgs": 0}


RANDOM_HYPS = """
([script, n]) => {
  let seed = 99; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  const words = script.split(/\\s+/), trace = [], errors = [];
  const junkWords = ['banana', 'quantum', 'umbrella', 'zebra', 'telescope', 'marmalade', 'xylophone', 'saxophone'];
  for (let i = 0; i < n; i++) {
    const k = Math.floor(rnd() * 6); let h;
    const many = (n, f) => Array.from({ length: n }, f);
    if (k === 0) {
      const a = Math.floor(rnd() * words.length);
      h = words.slice(a, a + 1 + Math.floor(rnd() * 12)).join(' ');
    } else if (k === 1) h = many(1 + Math.floor(rnd() * 10), () => junkWords[Math.floor(rnd() * 8)]).join(' ');
    else if (k === 2) h = String.fromCharCode(...many(Math.floor(rnd() * 80), () => 32 + Math.floor(rnd() * 5000)));
    else if (k === 3) h = '';
    else if (k === 4) h = 'one two three 4,000 5 1999 hundred ' + 'la '.repeat(Math.floor(rnd() * 300));
    else h = ['Thank you.', 'you', '...', 'Subtitles by the Amara.org community', '♪ music ♪'][Math.floor(rnd() * 5)];
    try { onHyp(h); } catch (e) { errors.push(String(e)); }
    trace.push(st.voiceWord);
  }
  return { trace, errors: errors.slice(0, 5) };
}
"""


def test_random_hypotheses(pages, srv):
    """Thousands of random transcripts (script fragments in any order, nonsense, symbols, empty, very
    long): never an error, never a step backwards, and nonsense alone never moves the text."""
    page = voice_page(pages, srv)
    out = page.evaluate(RANDOM_HYPS, [SAMPLE, 3000])
    assert out["errors"] == []
    trace = out["trace"]
    assert trace == sorted(trace)
    page = voice_page(pages, srv)
    nonsense = ["banana quantum umbrella zebra", "telescope marmalade xylophone", "♪ ♪ ♪", "la la la la la la la la"]
    assert page.evaluate(FEED, nonsense * 20)[-1] == -1


def test_long_talk(pages, srv):
    """A 45-minute talk (6,000 words, 75 slides): loads fast, and voice tracking stays fast to the end."""
    words = pseudo_words(6000, seed=11)
    lines = []
    for i in range(0, 6000, 12):
        if i % 80 == 0 and i:
            lines.append(f">>> CLICK {i // 80 + 1} · Part {i // 80 + 1}")
        lines.append(" ".join(words[i : i + 12]) + ".")
    script = "\n".join(lines)
    page = voice_page(pages, srv)
    ms = page.evaluate(
        "t => { const t0 = performance.now(); setScript(t, false); return performance.now() - t0 }", script
    )
    assert page.evaluate("WORDS.length") == 6000
    assert ms < 3000, f"loading took {ms:.0f} ms"
    page.evaluate("S.mode = 'voice'; st.paused = false; jumpTo(startProg(), true); st.lastUpd = performance.now()")
    out = page.evaluate(
        """hyps => { const t0 = performance.now(); let worst = 0;
            for (const h of hyps) {
              const a = performance.now(); onHyp(h); worst = Math.max(worst, performance.now() - a);
            }
            return { last: st.voiceWord, avg: (performance.now() - t0) / hyps.length, worst }; }""",
        windows(words),
    )
    assert out["last"] == 5999
    assert out["avg"] < 5, out  # Whisper answers about 4 times a second: this is a tiny share of it
    assert out["worst"] < 50, out
    page.keyboard.press("2")
    assert page.evaluate("estimate(0)") > 30 * 60  # auto mode sees a long talk too


# ---------------------------------------------------------------- display window and control windows


def test_display_window_follows(pages, srv):
    ctx = pages.context()
    main = pages.open(srv.url, ctx)
    disp = pages.open(srv.url + "?view=display", ctx)
    disp.wait_for_function(f"WORDS.length === {N}")
    assert disp.evaluate("VIEW") == "display"
    assert disp.evaluate("getComputedStyle(stageEl).transform") == "matrix(-1, 0, 0, 1, 0, 0)"  # mirrored
    assert disp.evaluate("document.body.classList.contains('nohud')")
    main.keyboard.press("1")
    main.keyboard.press("ArrowRight")
    target = main.evaluate("st.prog")
    disp.wait_for_function("t => Math.abs(displayTarget - t) < 1e-3", arg=target)
    disp.keyboard.press("ArrowRight")  # keys in the display window drive the control window
    main.wait_for_function("passageAt(st.prog) === 2")
    disp.keyboard.press("m")  # mirror: the display window's own setting
    assert disp.evaluate("S.mirrorH") is False
    assert main.evaluate("S.mirrorH") is False
    main.evaluate("setScript('A new script for both.', true)")
    disp.wait_for_function("WORDS.length === 5")
    disp.dispatch_event("#text .w[data-w='3']", "click")  # a click on a word, forwarded
    main.wait_for_function("wordBefore(st.prog + 1e-6) === 2")


def test_only_one_control_window(pages, srv):
    ctx = pages.context()
    first = pages.open(srv.url, ctx)
    second = pages.open(srv.url, ctx)
    first.wait_for_function("inactive && document.body.classList.contains('inactive')")
    assert second.evaluate("inactive") is False
    first.click("#takeBack")
    second.wait_for_function("inactive")
    assert first.evaluate("inactive") is False


# ---------------------------------------------------------------- odd scripts


@pytest.mark.parametrize("script", ["", "# only comments", "[VIDEO]\n>>> CLICK 2\n[PAUSE 2 s]", "One."])
def test_odd_scripts_do_not_break(pages, srv, script):
    page = pages.open(srv.url)
    page.evaluate("t => setScript(t, false)", script)
    for key in ["2", "Space", "ArrowRight", "ArrowLeft", "ArrowDown", "Home", "1", "PageDown", "s", "Escape"]:
        page.keyboard.press(key)
    page.evaluate("for (let i = 0; i < 100; i++) tickAuto(0.1); estimate(0); renderPanel();")
    page.evaluate("S.mode = 'voice'; st.lastUpd = 0; onHyp('hello there you are'); onHyp('one two three four five')")
    page.wait_for_timeout(300)  # a few frames and HUD updates


# ---------------------------------------------------------------- voice, end to end


def test_voice_mode_end_to_end(pages, live):
    """Fake mic → AudioWorklet → WebSocket → server → (fake) Whisper → alignment → scrolling."""
    s = live(FakeDecoder(ScriptReader(WORDS)))
    page = pages.open(s.url)
    page.keyboard.press("3")
    hud(page, "#hMode", "VOICE")
    page.wait_for_function("st.voiceOk")
    page.wait_for_function(f"st.voiceWord === {N - 1}", timeout=60_000)
    hud(page, "#hVoice", "Whisper")
    page.keyboard.press("Space")
    assert page.evaluate("st.paused")
    page.keyboard.press("1")
    page.wait_for_function("engine === null && !st.voiceOk")


def test_voice_mode_with_whisper_process(pages, live):
    """The same, through the real supervisor and a spawned recognizer process."""
    dec = server.Decoder(ScriptReader(WORDS, step=3))
    s = live(dec)
    t0 = time.monotonic()
    while not dec.ready:
        assert time.monotonic() - t0 < 60
        time.sleep(0.1)
    page = pages.open(s.url)
    page.keyboard.press("3")
    page.wait_for_function(f"st.voiceWord === {N - 1}", timeout=60_000)


def test_voice_status_when_whisper_is_missing(pages, live):
    s = live(FakeDecoder(state="unavailable"))
    page = pages.open(s.url)
    page.keyboard.press("3")
    hud(page, "#hVoice", "not available")


def test_rehearsal_records_and_saves(pages, live, data_dir):
    s = live(FakeDecoder(ScriptReader(WORDS)))
    page = pages.open(s.url)
    page.keyboard.press("3")
    page.wait_for_function("st.voiceOk")
    page.keyboard.press("r")
    page.wait_for_function(f"st.voiceWord === {N - 1}", timeout=60_000)
    page.keyboard.press("r")
    page.wait_for_function("document.querySelector('#panel').classList.contains('on')")
    folder = data_dir / "rehearsals"
    t0 = time.monotonic()
    while not list(folder.glob("*/journal.json")):
        assert time.monotonic() - t0 < 5
        time.sleep(0.1)
    rid = next(folder.glob("*/journal.json")).parent
    journal = json.loads((rid / "journal.json").read_text(encoding="utf-8"))
    assert journal["mode"] == "voice"
    assert journal["script"] == SAMPLE
    assert sum(x is not None for x in journal["reach"]) >= N // 2
    page.wait_for_timeout(600)  # the original-mic track closes 300 ms after the end
    names = sorted(p.name for p in rid.glob("*.wav"))
    assert "mic-original.wav" in names
    assert "whisper-16k.wav" in names
    assert page.inner_text("#panel").count("Your speed") >= 1


@pytest.fixture
def run_server_cli(tmp_path):
    """server.py started the way the launcher starts it (no Whisper needed for this check)."""
    import socket
    import subprocess
    import sys

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "HF_HUB_OFFLINE": "1", "PYTHONFAULTHANDLER": "1"}
    env["TELEPROMPTER_MODEL"] = "nobody/no-model"  # fails to load at once: the page must work anyway
    proc = subprocess.Popen(
        [sys.executable, str(REPO / "server.py"), "--port", str(port), "--data-dir", str(tmp_path / "d")],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    yield port, proc
    proc.terminate()  # what closing the Terminal window does
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        import signal

        proc.send_signal(signal.SIGABRT)  # faulthandler prints where every thread is stuck
        pytest.fail("the server did not stop within 10 s:\n" + proc.communicate(timeout=10)[0])


def test_server_starts_from_the_command_line(pages, run_server_cli):
    import urllib.request

    port, proc = run_server_cli
    url = f"http://127.0.0.1:{port}/"
    t0 = time.monotonic()
    while True:
        try:
            with urllib.request.urlopen(url + "api/health", timeout=1) as r:
                assert r.status == 200
            break
        except OSError:
            assert proc.poll() is None, proc.stdout.read() if proc.stdout else ""
            assert time.monotonic() - t0 < 30, "the server did not start"
            time.sleep(0.2)
    page = pages.open(url)
    assert page.evaluate("WORDS.length") == N  # an empty data folder: the sample script
    health = page.evaluate("fetch('/api/health').then(r => r.json())")
    assert health["ok"] is True
    assert health["version"] == server.__version__
    assert pathlib.Path(proc.args[-1]).is_dir()
