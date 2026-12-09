"""Topic video: each picture sketches itself, fills with colour, and facts appear at the side as the voice says them.

build.py hands over to this file when the JSON has "scenes" instead of "questions". Voices, key switching, the voice
cache, the queue file names (.done+2h etc.) and releases work exactly as for quiz videos. Format: topics/README.md.

meta (all optional): images (folder, default topics/<file name>), tts, intro, intro_points, outro, outro_points,
music (false = off), music_volume (default 0.35), sfx (false = off), sfx_volume (default 1.0), pronounce.
Own background music: put an mp3 in assets/music/. Without one, a soft original tune is generated here.
"""
import array
import asyncio
import hashlib
import html
import json
import os
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

W, H, FPS, SR = 1920, 1080, 25, 48000
DRAW, FILL_FROM, FILL_FOR = 3.2, 2.8, 1.8   # seconds: sketching, then the colour wash
FADE_IN, FADE_OUT = 0.3, 0.4
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")


# ---------------------------------------------------------------- images

def natural(p):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def find_images(data, json_file, scenes):
    """One picture per picture scene. Checked BEFORE any voice is made, so a missing file costs nothing.
    A scene's "image": "03" matches 03.png / 03_river.jpg. If the downloads kept random names, the files are used
    in name order, but only when their number is exactly the number of picture scenes."""
    meta = data["meta"]
    name = Path(json_file).stem.split(".done")[0]
    folder = Path(meta.get("images") or f"topics/{name}")
    if not folder.is_dir():
        raise SystemExit(f"Picture folder '{folder}' is not in the repo. Upload the pictures there first, then the JSON.")
    files = sorted((p for p in folder.iterdir() if p.suffix.lower() in IMG_EXT), key=natural)
    pics = [s for s in scenes if "quiz" not in s]
    found = []
    for n, s in enumerate(pics, 1):
        key = str(s.get("image") or f"{n:02d}").lower()
        key = Path(key).stem if Path(key).suffix in IMG_EXT else key
        hit = [p for p in files if p.stem.lower() == key] or \
              [p for p in files if re.match(re.escape(key) + r"(?!\d)", p.stem.lower())]
        found.append(hit[0] if len(hit) == 1 else None)
    if not all(found):
        if len(files) != len(pics):
            miss = [str(s.get("image") or f"{n:02d}") for n, (s, f) in enumerate(zip(pics, found), 1) if not f]
            raise SystemExit(f"'{folder}' has {len(files)} pictures, the JSON needs {len(pics)}. "
                             f"No single match for: {', '.join(miss)}. Name the files 01, 02, 03 ...")
        print("::warning::Picture names do not match the JSON, using them in file-name order. Check the video.")
        found = files
    for s, p in zip(pics, found):
        s["_img"] = p
        print(f"  picture {p.name} -> {s.get('title', '')}")


class Drawing:
    """A picture split into pencil lines (revealed stroke by stroke) and the full colour version."""

    def __init__(self, path, seed, bh=940, top=100):
        import cv2
        self.cv2 = cv2
        im = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if im is None:
            raise SystemExit(f"Cannot open the picture {path}")
        if im.ndim == 2:
            im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
        if im.shape[2] == 4:   # transparent background -> white
            al = im[:, :, 3:].astype(np.float32) / 255
            im = (im[:, :, :3] * al + 255 * (1 - al)).astype(np.uint8)
        g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
        ys, xs = np.where(g < 235)
        if len(ys):
            im = im[max(ys.min() - 8, 0):ys.max() + 8, max(xs.min() - 8, 0):xs.max() + 8]
        s = min(1250 / im.shape[1], bh / im.shape[0])
        im = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC)
        h, w = im.shape[:2]
        x0, y0 = 30 + (1250 - w) // 2, top + (bh - h) // 2
        self.full = np.full((H, W, 3), 255, np.uint8)
        self.full[y0:y0 + h, x0:x0 + w] = im
        g = cv2.cvtColor(self.full, cv2.COLOR_BGR2GRAY)
        ink = (cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 9) > 0) & (g < 200)
        self.ink = ink
        self.line = np.full_like(self.full, 255)
        self.line[ink] = (g[ink][:, None] * 0.55).astype(np.uint8)
        rng = np.random.default_rng(seed)
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        n, lab, _, ce = cv2.connectedComponentsWithStats(ink.astype(np.uint8), 8)
        key = (ce[:, 0] - x0) / w + 0.25 * np.sin(ce[:, 1] / 90) + rng.random(n) * 0.12
        rank = (np.argsort(np.argsort(key)) / n).astype(np.float32)
        order = rank[lab] * 0.8 + np.clip((xx - x0) / w, 0, 1) * 0.2
        cum = np.sort(order[ink])
        self.order = (np.searchsorted(cum, order) / max(1, len(cum))).astype(np.float32)
        noise = cv2.resize(rng.random((27, 48)).astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
        self.wash = ((xx - x0) / w + (yy - y0) / h) / 2 + (noise - 0.5) * 0.35

    def frame(self, t):
        cv2 = self.cv2
        if t >= FILL_FROM + FILL_FOR:
            return self.full.copy()
        fr = np.full((H, W, 3), 255, np.uint8)
        d = min(1.0, t / DRAW)
        m = self.ink & (self.order <= d)
        fr[m] = self.line[m]
        c = min(1.0, max(0.0, (t - FILL_FROM) / FILL_FOR))
        if c > 0:
            a = np.clip((c * 1.5 - 0.15 - self.wash) * 5, 0, 1)[..., None]
            fr = (fr * (1 - a) + self.full * a).astype(np.uint8)
        if 0 < t < DRAW:   # the pencil
            pts = np.argwhere(self.ink & (np.abs(self.order - d) < 0.004))
            if len(pts):
                py, px = np.median(pts, axis=0).astype(int)
                cv2.line(fr, (px, py), (px + 55, py - 80), (40, 40, 190), 14, cv2.LINE_AA)
                cv2.line(fr, (px, py), (px + 10, py - 15), (30, 30, 30), 8, cv2.LINE_AA)
        return fr


# ---------------------------------------------------------------- text layers

CSS = """
*{box-sizing:border-box;margin:0}
body{width:1920px;height:1080px;position:relative;overflow:hidden;font-family:'Noto Sans Devanagari','Noto Sans',sans-serif}
.brand{position:absolute;left:60px;top:34px;font-size:30px;font-weight:800;color:#888}
.panel{position:absolute;left:1310px;top:70px;width:560px;display:flex;flex-direction:column;gap:30px}
.h{font-size:54px;font-weight:800;color:#a3161b;border-bottom:6px solid #a3161b;padding-bottom:6px;line-height:1.3}
.c{background:#fff7f2;border-left:10px solid #d62828;border-radius:14px;padding:20px 24px;font-size:37px;font-weight:500;line-height:1.45;color:#222}
.t{background:#fff1b8;border-radius:14px;padding:18px 24px;font-size:36px;font-weight:800;color:#4a3b00;line-height:1.45}
b{font-weight:800;color:#a3161b}
.mid{position:absolute;left:160px;right:160px;top:0;bottom:0;display:flex;flex-direction:column;justify-content:center;gap:30px;text-align:center}
.big{font-size:84px;font-weight:800;color:#a3161b;line-height:1.35}
.sub{font-size:44px;font-weight:500;color:#333;line-height:1.5}
.qz{position:absolute;left:180px;right:180px;top:170px;bottom:50px;display:flex;flex-direction:column;justify-content:center;gap:26px}
.q{font-size:54px;font-weight:800;color:#1c1c1c;line-height:1.4;margin-bottom:12px}
.o{font-size:44px;font-weight:500;border:4px solid #e4d5cf;border-radius:18px;padding:18px 30px;color:#222;line-height:1.4}
.o.ok{border-color:#1e8e3e;background:#e6f6ea;font-weight:800}
.cap-on .qz{top:110px;bottom:215px}
.cap-on .mid{bottom:210px}
.cap{position:absolute;left:0;top:0;display:inline-block;max-width:1700px;text-align:center;background:rgba(20,33,61,.94);
 border-top:6px solid #fca311;border-radius:22px;padding:16px 44px 20px;font-size:46px;font-weight:600;line-height:1.4;color:#fff}
.cap b{color:#ffd166;font-weight:800}
"""


def rich(text):
    """HTML-safe text; **words** become bold red."""
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html.escape(str(text)))


def render_layers(bld, scenes, work, caps=True):
    from playwright.sync_api import sync_playwright
    out = work / "img" / "topic"
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome")
        except Exception:
            browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})

        def load(body):
            page.set_content(f"<meta charset=utf-8><style>{CSS}</style><body class='{'cap-on' if caps else ''}'><div class=brand>Target1st · HSSC Group D</div>{body}")
            page.evaluate("document.fonts.ready")

        for n, sc in enumerate(scenes):
            layers = []   # {"file", "card" (which spoken line shows it), "end_card" (the line at which it is replaced)}
            if sc["kind"] == "picture":
                # facts come in pages: when a page is full, its cards fade out together and the next page starts,
                # while the heading and the picture stay. Card numbers: 0 = heading, 1.. = facts, last = trick.
                head = f"<div class=h>{rich(sc['title'])}</div>"
                pages = sc["pages"]
                for pg, idx in enumerate(pages):
                    cards = [head] + [f"<div class=c>{rich(sc['points'][i])}</div>" for i in idx]
                    if pg == len(pages) - 1 and sc.get("trick"):
                        cards.append(f"<div class=t>ट्रिक: {rich(sc['trick'])}</div>")
                    load("<div class=panel>" + "".join(cards) + "</div>")
                    page.evaluate("""LIM => { const p = document.querySelector('.panel'); let z = 1;
                        while (p.getBoundingClientRect().bottom > LIM && z > 0.55) { z -= 0.03; p.style.zoom = z; } }""", 880 if caps else 1050)
                    nums = [0] + [i + 1 for i in idx] + ([len(sc["points"]) + 1] if pg == len(pages) - 1 and sc.get("trick") else [])
                    for e, card in enumerate(nums):
                        if e == 0 and pg > 0:
                            continue   # the heading is drawn once
                        page.evaluate("""k => { document.querySelector('.brand').style.visibility = k ? 'hidden' : 'visible';
                            [...document.querySelector('.panel').children].forEach((c, i) => c.style.visibility = i === k ? 'visible' : 'hidden'); }""", e)
                        f = out / f"{n:03d}_{card}.png"
                        page.screenshot(path=str(f), omit_background=True)
                        layers.append({"file": f, "card": card,
                                       "end_card": (pages[pg + 1][0] + 1) if e and pg < len(pages) - 1 else None})
            elif sc["kind"] == "quiz":
                q = sc["quiz"]
                for ans in (False, True):
                    opts = "".join(f"<div class='o{' ok' if ans and L == q['answer'] else ''}'>{L}) {rich(o)}</div>"
                                   for L, o in zip("ABCD", q["options"]))
                    load(f"<div class=qz><div class=q>{rich(q['q'])}</div>{opts}</div>")
                    page.evaluate("""() => { const e = document.querySelector('.qz'); let z = 1;
                        while (e.scrollHeight > e.clientHeight + 1 && z > 0.6) { z -= 0.04; [...e.children].forEach(c => c.style.zoom = z); } }""")
                    f = out / f"{n:03d}_{int(ans)}.png"
                    page.screenshot(path=str(f))
                    layers.append({"file": f, "card": int(ans)})
            else:   # intro / outro card
                lines = "".join(f"<div class=sub>{rich(x)}</div>" for x in sc["points"])
                load(f"<div class=mid><div class=big>{rich(sc['title'])}</div>{lines}</div>")
                f = out / f"{n:03d}_0.png"
                page.screenshot(path=str(f))
                layers.append({"file": f, "card": 0})
            sc["layers"] = layers
        browser.close()


# ---------------------------------------------------------------- the script (what is said, and when)

def chunks(text, limit=64):
    """Split a spoken line into caption pieces of about `limit` characters, at word breaks."""
    words, out, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > limit:
            out.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        if out and len(cur) < 12:
            out[-1] += " " + cur
        else:
            out.append(cur)
    return out


def render_captions(steps, scenes, work):
    """Closed captions: one transparent PNG per piece; each step gets step["caps"] = [(start, end, file)]."""
    from playwright.sync_api import sync_playwright
    out = work / "img" / "topic"
    keys_of = {}
    for n, sc in enumerate(scenes):
        if sc["kind"] == "picture":
            for i, p in enumerate(sc["points"]):
                keys_of[(n, i + 1)] = re.findall(r"\*\*(.+?)\*\*", p)
            if sc.get("trick"):
                keys_of[(n, len(sc["points"]) + 1)] = re.findall(r"\*\*(.+?)\*\*", sc["trick"])
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome")
        except Exception:
            browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": W, "height": H})
        page.set_content(f"<meta charset=utf-8><style>{CSS}</style><div class=cap id=c></div>")
        page.evaluate("document.fonts.ready")
        for si, st in enumerate(steps):
            st["caps"] = []
            if "say" not in st:
                continue
            raw = st["cap"].replace("**", "")
            parts = chunks(raw)
            span = max(0.3, st["dur"] - st["pause"])
            total_c = sum(len(x) for x in parts) or 1
            t, keys = st["t"], keys_of.get((st["scene"], st["card"]), [])
            for j, part in enumerate(parts):
                body = html.escape(part)
                for k in keys:
                    body = body.replace(html.escape(k), f"<b>{html.escape(k)}</b>")
                page.evaluate("b => { document.getElementById('c').innerHTML = b; }", body)
                f = out / f"cap_{si:04d}_{j}.png"
                page.locator("#c").screenshot(path=str(f), omit_background=True)
                d = span * len(part) / total_c
                st["caps"].append((t, t + d, f))
                t += d
        browser.close()


def plan_scenes(data, limit):
    meta = data["meta"]
    items = data["scenes"][:limit] if limit else data["scenes"]
    title = meta.get("title", "Haryana GK")
    scenes = [{"kind": "card", "title": title, "points": meta.get("intro_points", []),
               "say": [meta.get("intro") or f"{title}। ध्यान से देखिए, आख़िर में अपना स्कोर कमेंट कीजिए।"]}]
    for n, s in enumerate(items, 1):
        if "quiz" in s:
            q = s["quiz"]
            if len(q.get("options", [])) != 4 or q.get("answer") not in list("ABCD") or not q.get("q"):
                raise SystemExit(f"Scene {n}: a quiz needs a question, 4 options and an answer A, B, C or D.")
            qs, qsay = bld_point(q["q"])            # "shown || spoken" works here too
            opts = [bld_point(o) for o in q["options"]]
            scenes.append({"kind": "quiz", "title": "Quick check",
                           "quiz": {"q": qs, "options": [o[0] for o in opts], "answer": q["answer"],
                                    "say": q.get("say") or qsay, "say_opts": [o[1] for o in opts],
                                    "own_say": bool(q.get("say"))}})
            continue
        pts = [bld_point(p) for p in s.get("points", [])]
        if not s.get("title") or not 1 <= len(pts) <= 12:
            raise SystemExit(f"Scene {n}: needs a title and 1 to 12 points.")
        trick = bld_point(s["trick"]) if s.get("trick") else None
        per = max(2, int(meta.get("facts_per_page", 4)))     # at most this many fact cards on screen at once
        npg = -(-len(pts) // per)
        size = -(-len(pts) // npg)                           # pages of equal size: 6 facts = 3 + 3, not 4 + 2
        pages = [list(range(i, min(i + size, len(pts)))) for i in range(0, len(pts), size)]
        scenes.append({"kind": "picture", "title": s["title"], "_img": s.get("_img"), "pages": pages,
                       "points": [p[0] for p in pts], "trick": trick[0] if trick else None,
                       "say": [s.get("say") or s["title"]] + [p[1] for p in pts]
                              + ([f"ट्रिक। {trick[1]}"] if trick else [])})
    scenes.append({"kind": "card", "title": meta.get("outro_show", "अपना स्कोर कमेंट करें"),
                   "points": meta.get("outro_points", ["Telegram: @Target1stsupport"]),
                   "say": [meta.get("outro") or "कितने सवाल सही हुए, कमेंट में लिखिए। "
                           "ऐसे ही वीडियो के लिए Target1st को सब्सक्राइब करें।"]})
    return scenes


def bld_point(p):
    """"text", "shown || spoken" or {"show":..,"say":..} -> (shown, spoken)."""
    if isinstance(p, dict):
        show = p.get("show") or p.get("say") or ""
        say = p.get("say") or show
    else:
        show, _, say = str(p).partition("||")
        say = say or show
    return show.strip(), say.replace("**", "").strip()


def make_steps(bld, meta, scenes):
    steps = []
    countdown = float(meta.get("countdown", 5))
    for n, sc in enumerate(scenes):
        mode = "intro" if n == 0 else "outro" if n == len(scenes) - 1 else "topic"
        state = {"mode": mode} if mode != "topic" else {"mode": "topic", "i": n}
        mine = []

        def say(text, card, **more):
            mine.append({"state": state, "say": str(text), "cap": str(text), "scene": n, "card": card, **more})

        if sc["kind"] == "quiz":
            q = sc["quiz"]
            letters = ["ए", "बी", "सी", "डी"]
            say(q["say"] if q["own_say"] else q["say"] + " " + " ".join(f"ऑप्शन {l}, {o}।" for l, o in zip(letters, q["say_opts"])), 0)
            mine.append({"state": state, "silence": countdown, "scene": n, "card": 0, "count": True})
            k = "ABCD".index(q["answer"])
            say(f"सही जवाब है ऑप्शन {letters[k]}, {q['say_opts'][k]}।", 1, answer=True)
        else:
            for k, text in enumerate(sc["say"]):
                say(text, k)
        mine.append({"state": state, "silence": 1.0 if sc["kind"] == "picture" else 0.6, "scene": n,
                     "card": mine[-1]["card"], "tail": True})
        steps += mine
    pron = meta.get("pronounce") or {}
    for st in steps:
        if "say" in st:
            st["say"] = bld.spoken(st["say"].replace("**", ""), pron).replace(bld.SAY0, "").replace(bld.SAY1, "")
    return steps


def make_voice(bld, meta, steps, work, fake, provider):
    """Voice every line, then give each step an exact-length wav (same clean-up as quiz videos)."""
    asyncio.run(bld.tts_all(steps, meta, work, fake, provider))
    gem = provider == "gemini" and not fake
    speed = float(meta.get("gemini_speed", 1.3)) if gem else 1.0
    tempo = f",atempo={speed:.3f}" if speed != 1.0 else ""
    sq = float(meta.get("gemini_squeeze", 0.2)) if gem else 0
    squeeze = f",silenceremove=stop_periods=-1:stop_duration=0.45:stop_threshold=-45dB:stop_silence={sq:.2f}" if sq > 0 else ""
    pause = float(meta.get("pause", 0.35))
    for n, s in enumerate(steps):
        wav = work / "wav" / f"{n:04d}.wav"
        if "silence" in s:
            bld.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", f"{s['silence']:.3f}", str(wav)])
        else:
            own = s.get("edge_fb")
            bld.run(["ffmpeg", "-y", "-i", str(s["mp3"]), "-af",
                     f"{bld.TRIM}{'' if own else squeeze}{'' if own else tempo},apad=pad_dur={pause:.3f}",
                     "-ar", str(SR), "-ac", "1", str(wav)])
        s["wav"], s["dur"], s["pause"] = wav, bld.probe(wav), pause
        if "say" in s and s["dur"] < 0.3:
            raise SystemExit(f"Voice clip came out empty for: {s['say'][:60]}")
    # a picture must stay long enough to finish drawing and colouring
    for n in {s["scene"] for s in steps}:
        mine = [s for s in steps if s["scene"] == n]
        short = FILL_FROM + FILL_FOR + 1.5 - sum(s["dur"] for s in mine)
        if short > 0 and mine[0]["state"]["mode"] == "topic":
            tail = mine[-1]
            tail["silence"] = tail["dur"] = tail["silence"] + short
            bld.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", f"{tail['dur']:.3f}",
                     str(tail["wav"])])
    t = 0.0
    for s in steps:
        s["t"] = t
        t += s["dur"]
    lst = work / "audio.txt"
    lst.write_text("\n".join(f"file '{s['wav'].resolve()}'" for s in steps))
    bld.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(work / "audio.wav")])
    return t


# ---------------------------------------------------------------- music and sound effects

def write_wav(path, x):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def compose_music(path):
    """A soft original loop (warm pad + harp-like plucks), made from scratch so there is no copyright claim."""
    beat = 60 / 76
    bar = 4 * beat
    chords = [(48, 55, 59, 64), (45, 52, 55, 60), (41, 48, 52, 57), (43, 50, 55, 59),   # Cmaj7 Am7 Fmaj7 G
              (48, 55, 59, 64), (40, 47, 55, 59), (41, 48, 52, 57), (43, 50, 53, 59)]   # Cmaj7 Em Fmaj7 G7
    melody = [(76, None, 79, None), (72, None, None, 74), (76, None, 72, None), (74, None, None, None),
              (79, None, 76, None), (71, None, 74, None), (72, 74, 76, None), (74, None, None, None)]
    total = int(len(chords) * bar * SR)
    out = np.zeros(total)
    hz = lambda m: 440 * 2 ** ((m - 69) / 12)

    def add(at, sig):
        i = (int(at * SR) + np.arange(len(sig))) % total   # tails wrap round, so the loop has no seam
        np.add.at(out, i, sig)

    def pluck(note, dur, amp):
        t = np.arange(int(dur * SR)) / SR
        f = hz(note)
        s = sum(a * np.sin(2 * np.pi * f * k * t) * np.exp(-t * (2.2 + 1.8 * k))
                for k, a in ((1, 1.0), (2, 0.35), (3, 0.12)))
        return amp * s * np.minimum(1, t / 0.006)

    for b, ch in enumerate(chords):
        t0 = b * bar
        t = np.arange(int((bar + 0.9) * SR)) / SR
        env = np.minimum(1, t / 0.9) * np.minimum(1, (bar + 0.9 - t) / 0.9)
        pad = sum(np.sin(2 * np.pi * hz(m) * t) + np.sin(2 * np.pi * hz(m) * 1.004 * t) for m in ch[1:])
        add(t0, 0.030 * pad * env)
        add(t0, 0.11 * np.sin(2 * np.pi * hz(ch[0]) * t) * env)
        arp = (ch[0] + 12, ch[1] + 12, ch[2] + 12, ch[3] + 12, ch[2] + 12, ch[1] + 12, ch[2] + 12, ch[3] + 12)
        for k, m in enumerate(arp):
            add(t0 + k * beat / 2, pluck(m, 1.6, 0.11 if k % 2 == 0 else 0.075))
        for k, m in enumerate(melody[b]):
            if m:
                add(t0 + k * beat, pluck(m, 2.2, 0.10))
    for d, g in ((0.21, 0.22), (0.37, 0.14)):   # a little room echo
        out = out + g * np.roll(out, int(d * SR))
    write_wav(path, out / np.abs(out).max() * 0.6)


def effect_sounds(work):
    """The quiz videos' pop / ding / tick / whoosh, plus a pencil scratch and a soft chime."""
    import fx
    snd = {k: np.frombuffer(v.tobytes(), np.int16) / 32768 for k, v in fx.make_sfx(work).items()}
    rng = np.random.default_rng(7)
    t = np.arange(int(DRAW * SR)) / SR
    noise = np.diff(rng.standard_normal(len(t) + 1))
    noise = np.convolve(noise, np.ones(5) / 5, mode="same")
    strokes = np.interp(t, np.arange(0, DRAW + 0.3, 0.13), rng.random(len(np.arange(0, DRAW + 0.3, 0.13))) ** 2)
    snd["pencil"] = noise * strokes * np.minimum(1, t / 0.1) * np.minimum(1, (DRAW - t) / 0.3) * 0.55
    c = np.arange(int(1.4 * SR)) / SR
    snd["chime"] = sum(np.sin(2 * np.pi * f * c) * np.exp(-3.5 * c) * np.clip((c - d) / 0.01, 0, 1)
                       for f, d in ((1047, 0), (1319, 0.09), (1568, 0.18))) * 0.2
    return snd


def mix_audio(bld, meta, scenes, steps, work, total):
    track = np.zeros(int(total * SR) + SR)
    if meta.get("sfx", True):
        snd = effect_sounds(work)
        vol = float(meta.get("sfx_volume", 1.0))

        def put(t, name, v):
            a = int(t * SR)
            x = snd[name][:max(0, len(track) - a)]
            track[a:a + len(x)] += x * v * vol

        seen = set()
        for s in steps:
            sc, first = scenes[s["scene"]], s["scene"] not in seen
            seen.add(s["scene"])
            if first:
                if s["t"] > 0:
                    put(max(0, s["t"] - 0.3), "whoosh", 0.30)
                if sc["kind"] == "picture":
                    put(s["t"] + 0.05, "pencil", 0.45)
                    put(s["t"] + FILL_FROM + 0.4, "chime", 0.45)
            if sc["kind"] == "picture" and "say" in s and s["card"] > 0:
                last_is_trick = sc["trick"] and s["card"] == len(sc["points"]) + 1
                if any(pg[0] + 1 == s["card"] for pg in sc["pages"][1:]):
                    put(max(0, s["t"] - 0.35), "whoosh", 0.22)   # the next page of facts comes in
                put(s["t"], "ding" if last_is_trick else "pop", 0.28)
            if s.get("count"):
                for k in range(int(s["dur"])):
                    put(s["t"] + k, "tick", 0.5)
            if s.get("answer"):
                put(s["t"], "ding", 0.45)
    write_wav(work / "sfx.wav", track)
    out = work / "mix.wav"
    cmd = ["ffmpeg", "-y", "-i", str(work / "audio.wav"), "-i", str(work / "sfx.wav")]
    music = None
    if meta.get("music", True) is not False:
        folder = Path(__file__).resolve().parent / "assets" / "music"
        own = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg", ".aac")) \
            if folder.is_dir() else []
        if own:
            music = own[int(hashlib.md5(str(meta.get("title", "")).encode()).hexdigest(), 16) % len(own)]
            print(f"Music: {music.name}", flush=True)
        else:
            music = work / "tune.wav"
            compose_music(music)
    if music:
        mv = float(meta.get("music_volume", 0.35))
        cmd += ["-stream_loop", "-1", "-i", str(music)]
        fc = (f"[0:a]aresample={SR},asplit[v][key];"
              f"[2:a]aresample={SR},aformat=channel_layouts=mono,loudnorm=I=-20:TP=-3,aresample={SR},volume={mv},"
              f"atrim=0:{total:.3f},afade=t=in:d=1,afade=t=out:st={max(0, total - 2):.3f}:d=2[m];"
              f"[m][key]sidechaincompress=threshold=0.03:ratio=3:attack=40:release=500[duck];"   # quieter under the voice
              f"[v][1:a][duck]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.95[a]")
    else:
        fc = "[0:a][1:a]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]"
    bld.run(cmd + ["-filter_complex", fc, "-map", "[a]", "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(out)])
    return out


# ---------------------------------------------------------------- picture track

def over(base, layer, a=1.0, dx=0):
    """Blend a transparent text layer (only the box that has pixels) onto the frame."""
    if a <= 0:
        return
    img, (y0, y1, x0, x1) = layer
    x1 = min(x1, W - dx)
    part = img[:y1 - y0, :x1 - x0]
    al = part[:, :, 3:].astype(np.float32) / 255 * a
    reg = base[y0:y1, x0 + dx:x1 + dx]
    reg[:] = (reg * (1 - al) + part[:, :, :3] * al).astype(np.uint8)


def load_layer(path):
    import cv2
    im = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if im.shape[2] == 3:
        return im
    ys, xs = np.where(im[:, :, 3] > 0)
    box = (ys.min(), ys.max() + 1, xs.min(), xs.max() + 1) if len(ys) else (0, 1, 0, 1)
    return im[box[0]:box[1], box[2]:box[3]], box


def draw_timer(fr, remaining, whole):
    """Quiz countdown: a red ring that empties, and the seconds left in the middle."""
    import cv2
    cx, cy, r = 1790, 100, 62
    cv2.circle(fr, (cx, cy), r, (228, 228, 228), 12, cv2.LINE_AA)
    cv2.ellipse(fr, (cx, cy), (r, r), -90, 0, 360 * max(0.0, remaining) / whole, (40, 40, 214), 12, cv2.LINE_AA)
    txt = str(max(1, int(np.ceil(remaining - 1e-6))))
    (tw, th), _ = cv2.getTextSize(txt, cv2.FONT_HERSHEY_SIMPLEX, 2.0, 6)
    cv2.putText(fr, txt, (cx - tw // 2, cy + th // 2), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (40, 40, 214), 6, cv2.LINE_AA)


def write_video(scenes, steps, audio, total, mp4, work, caps=True):
    import cv2
    log = open(work / "ffmpeg.log", "w")
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
         "-i", str(audio), "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "160k", "-t", f"{total:.3f}", "-movflags", "+faststart", str(mp4)],
        stdin=subprocess.PIPE, stdout=log, stderr=log)
    frame = 0
    for n, sc in enumerate(scenes):
        mine = [s for s in steps if s["scene"] == n]
        t0, end = mine[0]["t"], mine[-1]["t"] + mine[-1]["dur"]
        layers = [load_layer(d["file"]) for d in sc["layers"]]
        ends = [d.get("end_card") for d in sc["layers"]]
        cards_of = [d["card"] for d in sc["layers"]]
        timer = next(((s["t"] - t0, s["t"] - t0 + s["dur"]) for s in mine if s.get("count")), None)
        drawing = (Drawing(sc["_img"], n, 770, 95) if caps else Drawing(sc["_img"], n)) if sc["kind"] == "picture" else None
        cap_list = []
        if caps:
            for s in mine:
                for a, b, f in s.get("caps", []):
                    im = cv2.imread(str(f), cv2.IMREAD_UNCHANGED)
                    h, w = im.shape[:2]
                    cap_list.append((a - t0, b - t0, (im, (1050 - h, 1050, (W - w) // 2, (W - w) // 2 + w))))
        starts = {}
        for s in mine:
            starts.setdefault(s["card"], s["t"] - t0)
        last_key = last_bytes = None
        stop = max(frame + 1, round(end * FPS))
        while frame < stop:
            t = frame / FPS - t0
            fade = round(max(0.0, min(1.0, t / FADE_IN, (end - t0 - t) / FADE_OUT)), 3)
            if drawing:
                def alpha(k):
                    a = max(0.0, min(1.0, (t - starts.get(cards_of[k], 1e9)) / 0.4))
                    if ends[k] is not None:      # a full page of facts fades out just before the next page starts
                        a = min(a, 1 - max(0.0, min(1.0, (t - (starts[ends[k]] - 0.35)) / 0.3)))
                    return round(a, 3)
                appear = tuple(alpha(k) for k in range(len(layers)))
                key = (min(t, FILL_FROM + FILL_FOR), appear, fade)
            else:
                card = max((c for c, at in starts.items() if t >= at), default=0)
                left = round((timer[1] - t) * FPS) if timer and timer[0] <= t < timer[1] else None
                key = (card, fade, left)
            ci = next((i for i, c in enumerate(cap_list) if c[0] <= t < c[1]), None)
            ca = round(min(1.0, (t - cap_list[ci][0]) / 0.12), 2) if ci is not None else 0
            key = key + (ci, ca)
            if key != last_key:   # nothing moving -> send the same frame again (much faster)
                if drawing:
                    fr = drawing.frame(max(0.0, t))
                    for k, a in enumerate(appear):
                        over(fr, layers[k], a, int((1 - a) * 40) if cards_of[k] else 0)
                else:
                    fr = layers[card].copy()
                    if left is not None:
                        draw_timer(fr, left / FPS, timer[1] - timer[0])
                if ci is not None:
                    over(fr, cap_list[ci][2], ca)
                if fade < 1:
                    fr = (255 - (255 - fr.astype(np.float32)) * fade).astype(np.uint8)
                last_key, last_bytes = key, fr.tobytes()
            ff.stdin.write(last_bytes)
            frame += 1
        print(f"  scene {n + 1}/{len(scenes)} done", flush=True)
    ff.stdin.close()
    if ff.wait() != 0:
        raise SystemExit("ffmpeg failed:\n" + (work / "ffmpeg.log").read_text()[-1500:])


# ---------------------------------------------------------------- entry point

def build(bld, data, args):
    meta = data["meta"]
    provider = bld.pick(args.tts, meta.get("tts"), "edge", ["edge", "gemini", "sarvam"])
    out = Path(args.out)
    work = out / "work"
    for d in ("audio", "img", "wav"):
        (work / d).mkdir(parents=True, exist_ok=True)
    items = data["scenes"][:args.limit] if args.limit else data["scenes"]
    find_images(data, args.json_file, items)
    scenes = plan_scenes(data, args.limit)
    steps = make_steps(bld, meta, scenes)
    print(f"Topic video: {len(scenes)} scenes, tts={provider}", flush=True)
    caps = meta.get("captions", True) not in (False, "false", "no", 0)
    render_layers(bld, scenes, work, caps)   # before the voice: a layout problem then costs nothing
    total = make_voice(bld, meta, steps, work, args.fake_tts, provider)
    if caps:
        render_captions(steps, scenes, work)
    audio = mix_audio(bld, meta, scenes, steps, work, total)
    mp4 = out / "video.mp4"
    write_video(scenes, steps, audio, total, mp4, work, caps)
    timeline = [(s["t"], s["dur"] - s["pause"], s["say"], bld.line_weight(s["say"]), bool(s.get("edge_fb")))
                for s in steps if "say" in s]
    bld.sync_report(mp4, total, timeline, meta)
    title = f'{meta.get("title", "Haryana GK")} | HSSC Group D | {meta.get("channel", "Target1st")}'
    desc, seen = [title, "", "Chapters:"], set()
    for s in steps:
        if s["scene"] not in seen:
            seen.add(s["scene"])
            n = s["scene"]
            name = "Intro" if n == 0 else "Outro" if n == len(scenes) - 1 else scenes[n]["title"]
            desc.append(f"{bld.fmt_time(s['t'])} {name}")
    (out / "description.txt").write_text("\n".join(desc), encoding="utf-8")
    if total < 490 and not args.limit:
        print(f"::warning::This video is {bld.fmt_time(total)} long. YouTube adds mid-roll ads only from 8:00, so aim for 8:30 to 9:30: add a picture scene or a quiz.")
    print(f"Done: {mp4}  ({bld.fmt_time(total)} long)")
