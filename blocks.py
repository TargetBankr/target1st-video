"""Block videos: one engine for every kind of video (topic, concept, cutoff/update, strategy, Q&A).

build.py hands over to this file when the JSON has "blocks". A video is a list of blocks; each block is one
animated scene (picture that draws itself, flow chart, table, chart, rapid fire, spot the mistake ...).
Voices, key switching, the voice cache, queue file names and releases work exactly as for quiz videos.
Full block list, fields and templates: templates/README.md. Ready examples: templates/examples/.

How it works
  1. plan    every block says what is spoken (lines) and where the viewer gets thinking time (silences)
  2. voice   the lines are voiced (Gemini / Sarvam / Edge, cached) -> exact start time of every line
  3. html    every block becomes one HTML page whose animations start exactly on its lines
  4. frames  Chrome plays each page frame by frame (2 pages at a time) -> FFmpeg -> MP4, plus voice, sfx, music
"""
import asyncio
import hashlib
import html as H
import json
import math
import os
import random
import re
import subprocess
import sys
import wave
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
W, HGT, FPS, SR = 1920, 1080, 25, 48000
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")

# ------------------------------------------------------------------ templates and themes

THEMES = {   # bg, bg2, ink, sub, accent, accent2, card, card_ink, mark (highlighter), good, bad
    "paper":     ("#fffaf2", "#ffe9d6", "#1f1a17", "#6b5d55", "#d62828", "#f77f00", "#ffffff", "#1f1a17", "#ffe066", "#1e9e4a", "#d62828"),
    "mint":      ("#f1fbf6", "#d3f3e3", "#10302a", "#4c6b63", "#0f8a5f", "#f4a259", "#ffffff", "#10302a", "#ffe066", "#0f8a5f", "#e63946"),
    "chalk":     ("#1f3b2d", "#284b39", "#f4f1e8", "#c9d4c5", "#ffd166", "#ef8354", "#2c5240", "#f4f1e8", "#ffd166", "#8be28b", "#ff7b7b"),
    "blueprint": ("#0d2a4a", "#14396a", "#eaf3ff", "#a9c3e6", "#4cc9f0", "#ffd166", "#173f6e", "#eaf3ff", "#ffd166", "#7bf1a8", "#ff8fa3"),
    "news":      ("#0b1633", "#16244d", "#ffffff", "#b9c3dd", "#fca311", "#e63946", "#1b2b5a", "#ffffff", "#ffd166", "#3ddc84", "#ff5d6c"),
    "sunset":    ("#fff4ec", "#ffd9c2", "#2b1b3d", "#6d5a80", "#7b2cbf", "#ff6d00", "#ffffff", "#2b1b3d", "#ffd60a", "#2a9d8f", "#e63946"),
}
TEMPLATES = {
    "sketch":   {"themes": ["paper", "mint", "sunset"], "tag": "HSSC Group D"},
    "concept":  {"themes": ["chalk", "blueprint", "paper"], "tag": "Concept Clarity"},
    "update":   {"themes": ["news", "blueprint"], "tag": "Exam Update"},
    "strategy": {"themes": ["sunset", "paper", "mint"], "tag": "Strategy"},
}
# Voice mood per block type. NEVER send an English instruction in front of the Hindi text ("say this like a teacher:"):
# Gemini reads it aloud and switches to an English accent. Two safer ways, both OFF by default, choose with meta
# "voice_mood": "tags" (one short English tag like [cheerfully] before the line, the way Gemini 3.1 TTS documents it) or
# "structured" (direction block above a "#### TEXT" marker; it sounded right in a listening test but later leaked into the
# audio). Default is now "off" (plain text, nothing in front of the script). If a clip ever sounds like the instruction is read aloud, use "off".
# Soft clip edges: Gemini clips end abruptly, which made a "computer disconnecting" click at every cut. Trim with a lower threshold
# (keeps quiet word endings), fade in 0.04 s, add 0.15 s of silence and fade the end out over 0.25 s (areverse trick, no duration needed).
TRIM_SOFT = ("silenceremove=start_periods=1:start_threshold=-60dB,areverse,"
             "silenceremove=start_periods=1:start_threshold=-60dB,areverse")
FADES = ",afade=t=in:d=0.04,apad=pad_dur=0.15,areverse,afade=t=in:d=0.25,areverse"
DEFAULT_MOOD = "off"   # 14 Dec 2026: "structured" made Gemini speak part of the English direction/marker before the script. Plain text only now; "tags"/"structured" in meta stay opt-in.
MOODS = {   # name: (tag, style words, pace words)
    "excited": ("cheerfully", "energetic, warm and excited", "brisk"),
    "calm": ("warmly", "clear, warm and patient, like a good teacher", "steady"),
    "fast": ("cheerfully", "high energy, like a rapid fire quiz host", "quick"),
    "suspense": ("thoughtfully", "curious and slightly suspenseful", "measured"),
    "serious": ("gently", "confident and serious, like a news anchor", "steady"),
    "happy": ("cheerfully", "cheerful and smiling", "brisk"),
}


def mood_wrap(mood, mode):
    """Returns a template with {t} for the spoken text, or None for plain text (no mood)."""
    if mode not in ("tags", "structured") or mood not in MOODS:
        return None
    tag, style, pace = MOODS[mood]
    if mode == "tags":
        return f"[{tag}] {{t}}"
    return ("Synthesize speech for the performance defined below. Read aloud only the text under the TEXT marker. "
            "Everything above it is direction only and must never be spoken.\n\n### PERFORMANCE\nStyle: " + style + ". Pace: " + pace +
            ". Accent: natural Indian Hindi.\n\n#### TEXT\n{t}")


BLOCK_STYLE = {"hook": "excited", "intro": "excited", "level": "excited", "rapid": "fast", "spot": "suspense",
               "trap": "suspense", "pause": "suspense", "blank": "suspense", "odd": "suspense", "count": "serious",
               "chart": "serious", "table": "serious", "outro": "happy", "poll": "happy", "cta": "happy"}

LETTERS_HI = ["ए", "बी", "सी", "डी"]

# ------------------------------------------------------------------ text helpers


def split_pair(p):
    """"text", "shown || spoken" or {"show","say"} -> (shown, spoken)."""
    if isinstance(p, dict):
        show = p.get("show") or p.get("text") or p.get("say") or ""
        say = p.get("say") or show
    else:
        show, _, say = str(p).partition("||")
        say = say or show
    return show.strip(), say.replace("**", "").strip()


def rich(text, mark=True):
    """HTML-safe; **word** -> highlighted word (the highlighter sweeps over it after the line appears)."""
    t = H.escape(str(text))
    return re.sub(r"\*\*(.+?)\*\*", (r"<b class=mk>\1</b>" if mark else r"<b>\1</b>"), t)


def keys_of(text):
    return re.findall(r"\*\*(.+?)\*\*", str(text))


def a(t):
    return f"{t:.3f}"


# ------------------------------------------------------------------ block base


class Block:
    """A block plans its spoken lines (plan) and, once their times are known, writes its HTML (html)."""
    kind = "block"
    picture = False

    def __init__(self, b, ctx, n):
        self.b, self.ctx, self.n = b, ctx, n
        self.lines = []          # {"say", "cap", "keys"} or {"silence": s, "count": True}
        self.sfx = []            # (t, name, vol) block-relative, filled by html()
        self.score_at = []       # block-relative times at which an answer is revealed (Q counter +1)
        self.questions = 0

    # --- planning
    def say(self, item, cap=True):
        show, spoken = split_pair(item)
        if not spoken:
            return None
        self.lines.append({"say": spoken, "cap": spoken if cap else "", "keys": keys_of(show)})
        return len(self.lines) - 1

    def wait(self, secs, count=False):
        self.lines.append({"silence": float(secs), "count": count})
        return len(self.lines) - 1

    def plan(self):
        raise NotImplementedError

    # --- after voice: self.T = [start of each line], self.D = block length
    def t(self, k, off=0.0):
        if k is None:
            return off
        return self.T[k] + off

    def end_of(self, k):
        return self.T[k] + self.lines[k]["dur"]

    def html(self):
        raise NotImplementedError

    def title(self):
        return split_pair(self.b.get("title") or self.b.get("text") or self.b.get("q") or self.kind)[0].replace("**", "")


def el(tag, cls, inner, t=None, fx="pop", d=0.0, style="", extra=""):
    attrs = f' class="{cls}"' if cls else ""
    if t is not None:
        attrs += f' data-t="{a(t + d)}" data-fx="{fx}"'
    if style:
        attrs += f' style="{style}"'
    return f"<{tag}{attrs}{extra}>{inner}</{tag}>"


def btitle(blk, extra=""):
    t = split_pair(blk.b.get("title", ""))[0]
    return el("div", "btitle", rich(t) + extra, 0.05, "slide-l") if t else ""


def stamp_html(blk, t):
    p = blk.b.get("pyq")
    if not p:
        return ""
    blk.sfx.append((t, "boom", 0.5))
    return el("div", "stamp", f"✔ {H.escape(str(p))} में पूछा गया", t, "stamp")


# ------------------------------------------------------------------ the blocks


class Intro(Block):
    kind = "intro"

    def plan(self):
        m = self.ctx["meta"]
        self.k0 = self.say(m.get("intro") or f"{m.get('title', '')}। आख़िर तक देखिए, बीच में सवाल भी आएँगे।")

    def html(self):
        m, st = self.ctx["meta"], self.ctx["stats"]
        title = split_pair(m.get("title", ""))[0].replace("**", "")   # words are split one by one, so **bold** would show as literal stars
        words = title.split()
        ws = "".join(el("span", "w", rich(w, False), 0.25 + i * 0.12, "drop") for i, w in enumerate(words))
        chips = []
        for i, (ico, num, lab) in enumerate(st):
            chips.append(el("div", "chip", f"<span class=e>{ico}</span><span class=num data-count='{num}' "
                                            f"data-from='{a(0.9 + i * 0.25)}'>0</span><span>{H.escape(lab)}</span>",
                            0.9 + i * 0.25, "rise"))
        self.sfx += [(0.0, "riser", 0.4), (0.9, "pop", 0.3)]
        tag = H.escape(self.ctx["tag"])
        return (f"<div class=introbox>{el('div', 'tag', tag, 0.05, 'slide-l')}<div class=bigt>{ws}</div>"
                f"<div class=chips>{''.join(chips)}</div>{self.ctx['levelmap'](self.D * 0.55, None)}</div>")


class Hook(Block):
    kind = "hook"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or self.b.get("text", ""))

    def html(self):
        txt = split_pair(self.b.get("text", ""))[0]
        words = txt.split()
        step = min(0.28, max(0.12, (self.lines[0]["dur"] * 0.7) / max(1, len(words))))
        ws = "".join(el("span", "w", rich(w, False), 0.15 + i * step, "drop") for i, w in enumerate(words))
        emo = self.b.get("emoji", "🤔")
        sub = split_pair(self.b["sub"])[0] if self.b.get("sub") else ""
        self.sfx.append((0.0, "riser", 0.35))
        self.sfx.append((0.15 + len(words) * step, "boom", 0.4))
        return (f"<div class=hook>{el('div', 'bigemo', emo, 0.0, 'spin-in')}<div class=hookt>{ws}</div>"
                + (el("div", "hooks", rich(sub), 0.3 + len(words) * step, "rise") if sub else "") + "</div>")


class Level(Block):
    kind = "level"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or f"लेवल {self.ctx['level_no']}। {self.b.get('name', '')}")

    def html(self):
        self.sfx += [(0.0, "riser", 0.35), (0.45, "boom", 0.35)]
        n = self.ctx["level_no"]
        name = H.escape(split_pair(self.b.get("name", ""))[0])
        return (f"<div class=lvl>{el('div', 'lvln', f'LEVEL {n}', 0.1, 'stamp')}"
                f"{el('div', 'lvlname', name, 0.45, 'rise')}{self.ctx['levelmap'](0.7, n)}</div>")


class Sketch(Block):
    """Picture that draws itself (pencil), splashes into colour, camera drifts; facts pop in at the side."""
    kind = "sketch"
    picture = True

    def plan(self):
        b = self.b
        self.k0 = self.say(b.get("say") or b.get("title", ""))
        self.pts = [self.say(p) for p in b.get("points", [])]
        self.ktr = self.say(f"ट्रिक। {split_pair(b['trick'])[1]}") if b.get("trick") else None

    def html(self):
        b, img = self.b, self.ctx["img"](self)
        draw = 1.1
        cards = []
        for i, (p, k) in enumerate(zip(b.get("points", []), self.pts)):
            show = split_pair(p)[0]
            ico = (b.get("icons") or [])[i] if i < len(b.get("icons") or []) else ""
            ico = f"<span class=ico>{ico}</span>" if ico else ""
            cards.append(el("div", "fact", ico + f"<span>{rich(show)}</span>", self.t(k), "slide-r"))
            self.sfx.append((self.t(k), "pop", 0.28))
        if self.ktr is not None:
            cards.append(el("div", "trick", f"💡 {rich(split_pair(b['trick'])[0])}", self.t(self.ktr), "stamp"))
            self.sfx.append((self.t(self.ktr), "ding", 0.35))
        per = int(self.ctx["meta"].get("facts_per_page", 4))
        # facts beyond one page: older cards leave when a new page starts
        page_html = []
        for i in range(0, len(cards), per):
            grp = cards[i:i + per]
            nxt = i + per
            out = ""
            if nxt < len(cards):
                k_next = self.pts[nxt] if nxt < len(self.pts) else self.ktr
                out = f' data-out="{a(self.t(k_next) - 0.35)}"'
            page_html.append(f"<div class=fpage{out}>" + "".join(grp) + "</div>")
        self.sfx += [(0.05, "pencil", 0.45), (draw + 0.05, "chime", 0.35)]
        head = el("div", "shead", rich(split_pair(b.get("title", ""))[0]), 0.1, "slide-r")
        return (f"<div class=sk><div class=frame data-cam='kb' data-dur='{a(self.D)}'>"
                f"<img class=full src='{img['full']}' data-t='{a(draw * 0.75)}' data-fx='splash'>"
                f"<img class=ink src='{img['ink']}' data-t='0.05' data-fx='wipe' data-dur='{a(draw)}'>"
                f"<div class=pencil data-t='0.05' data-fx='pencil' data-dur='{a(draw)}'>✏️</div></div>"
                f"<div class=side>{head}<div class=fstack>{''.join(page_html)}</div>{stamp_html(self, self.t(self.k0, 0.8))}</div></div>")


class Callout(Block):
    """Camera zooms into parts of the picture; a pen circles each part and a label pops up."""
    kind = "callout"
    picture = True
    SPOT = {"top-left": (25, 25), "top": (50, 22), "top-right": (75, 25), "left": (22, 50), "center": (50, 50),
            "right": (78, 50), "bottom-left": (25, 75), "bottom": (50, 78), "bottom-right": (75, 75)}

    def plan(self):
        b = self.b
        self.k0 = self.say(b["say"]) if b.get("say") else None
        spots = b.get("spots") or [{"spot": b.get("spot", "center"), "label": b.get("label", ""), "say": b.get("label_say")}]
        self.spots = []
        for s in spots:
            k = self.say(s.get("say") or s.get("label", ""))
            self.spots.append((s, k))

    def html(self):
        img = self.ctx["img"](self)
        cams, marks = [], []
        for i, (s, k) in enumerate(self.spots):
            x, y = self.SPOT.get(str(s.get("spot", "center")).lower(), (50, 50))
            t0 = self.t(k, -0.2)
            cams.append([round(t0, 3), x, y, float(s.get("zoom", 1.9))])
            label = rich(split_pair(s.get("label", ""))[0])
            out = self.t(self.spots[i + 1][1], -0.45) if i + 1 < len(self.spots) else None
            o = f' data-out="{a(out)}"' if out is not None else ""
            lab_cls = "lab up" if y > 60 else "lab"
            marks.append(f"<div class=spotwrap style='left:{x}%;top:{y}%'{o}><svg class=ring viewBox='0 0 100 100'><ellipse cx=50 cy=50 rx=44 ry=38 "
                         f"pathLength=1 data-t='{a(t0 + 0.75)}' data-fx='draw' data-dur='0.6'/></svg>"
                         + el("div", lab_cls, label, t0 + 1.1, "pop") + "</div>")
            self.sfx += [(t0, "whoosh", 0.3), (t0 + 0.75, "pencil_s", 0.4), (t0 + 1.1, "pop", 0.3)]
        if cams:
            cams.append([round(self.D - 0.9, 3), 50, 50, 1.0])
        intro = el("div", "ctitle", rich(split_pair(self.b.get("title", ""))[0]), 0.1, "slide-l") if self.b.get("title") else ""
        return (f"<div class=co>{intro}<div class='frame big' data-cam='{H.escape(json.dumps(cams))}'>"
                f"<img class=full src='{img['full']}' style='opacity:1'><div class=marks>{''.join(marks)}</div></div></div>")


class Points(Block):
    kind = "points"

    def plan(self):
        self.k0 = self.say(self.b["say"]) if self.b.get("say") else None
        self.ks = [self.say(p) for p in self.b.get("points", [])]

    def html(self):
        cards = []
        ic = self.b.get("icons") or []
        for i, (p, k) in enumerate(zip(self.b.get("points", []), self.ks)):
            ico = ic[i] if i < len(ic) else "👉"
            fx = "slide-l" if i % 2 == 0 else "slide-r"
            cards.append(el("div", "pcard", f"<span class=ico>{ico}</span><span>{rich(split_pair(p)[0])}</span>",
                            self.t(k), fx, extra=f" data-live='{a(self.t(k))}-{a(self.end_of(k))}'"))
            self.sfx.append((self.t(k), "pop", 0.28))
        return (f"<div class=pts>{btitle(self)}"
                f"<div class=plist n{len(cards)}>{''.join(cards)}</div>{stamp_html(self, self.t(self.k0, 0.6) if self.k0 is not None else 0.6)}</div>")


class Flow(Block):
    kind = "flow"

    def plan(self):
        self.k0 = self.say(self.b["say"]) if self.b.get("say") else None
        self.ks = [self.say(s) for s in self.b.get("steps", [])]

    def html(self):
        steps = self.b.get("steps", [])
        n = len(steps)
        cols = n if n <= 4 else math.ceil(n / 2)
        boxes = []
        for i, (s, k) in enumerate(zip(steps, self.ks)):
            r, c = divmod(i, cols)
            if r % 2 == 1:
                c = cols - 1 - c   # snake: second row runs right to left
            t = self.t(k)
            boxes.append(el("div", "fbox", f"<span class=fnum>{i + 1}</span>{rich(split_pair(s)[0])}", t, "pop",
                            style=f"grid-row:{r + 1};grid-column:{c * 2 + 1}"))
            if i + 1 < n:
                r2, c2 = divmod(i + 1, cols)
                if r2 % 2 == 1:
                    c2 = cols - 1 - c2
                if r2 == r:
                    arrow, pos = ("➜" if c2 > c else "⬅"), f"grid-row:{r + 1};grid-column:{min(c, c2) * 2 + 2}"
                else:
                    arrow, pos = "⬇", f"grid-row:{r + 1};grid-column:{c * 2 + 1};align-self:end;margin-bottom:-58px"
                tk = self.t(self.ks[i + 1], -0.35)
                boxes.append(el("div", "farrow", arrow, tk, "grow-x" if r2 == r else "grow-y", style=pos))
                self.sfx.append((tk, "swoosh", 0.25))
            self.sfx.append((t, "pop", 0.3))
        tmpl = " ".join(["1fr", "90px"] * cols)[:-5]
        return (f"<div class=flow>{btitle(self)}"
                f"<div class=fgrid style='grid-template-columns:{tmpl}'>{''.join(boxes)}</div></div>")


class Compare(Block):
    kind = "compare"

    def plan(self):
        self.k0 = self.say(self.b["say"]) if self.b.get("say") else None
        L, R = self.b.get("left", {}), self.b.get("right", {})
        li, ri = L.get("items", []), R.get("items", [])
        self.kl, self.kr = [None] * len(li), [None] * len(ri)
        if self.b.get("mode") in ("myth", "dodont"):     # pairwise: myth then its fact
            for i in range(max(len(li), len(ri))):
                if i < len(li):
                    self.kl[i] = self.say(li[i])
                if i < len(ri):
                    self.kr[i] = self.say(ri[i])
        else:
            self.kl = [self.say(x) for x in li]
            self.kr = [self.say(x) for x in ri]

    def html(self):
        mode = self.b.get("mode", "vs")
        L, R = self.b.get("left", {}), self.b.get("right", {})
        heads = {"myth": ("❌ MYTH", "✅ FACT"), "dodont": ("🚫 मत करो", "✅ करो")}.get(mode)
        lh = H.escape(split_pair(L.get("head", heads[0] if heads else "A"))[0])
        rh = H.escape(split_pair(R.get("head", heads[1] if heads else "B"))[0])

        def col(items, ks, side):
            out = []
            for i, (x, k) in enumerate(zip(items, ks)):
                t = self.t(k)
                cls = "citem " + ("bad" if side == "l" and mode in ("myth", "dodont") else "good" if mode in ("myth", "dodont") else "")
                inner = rich(split_pair(x)[0])
                if side == "l" and mode == "myth":
                    ts = self.t(self.kr[i]) if i < len(self.kr) and self.kr[i] is not None else t + 1.2
                    inner += el("i", "strike", "", ts, "grow-x")
                out.append(el("div", cls, inner, t, "slide-l" if side == "l" else "slide-r"))
                self.sfx.append((t, "buzz" if "bad" in cls else "pop", 0.25))
            return "".join(out)

        vs = el("div", "vs", "VS" if mode == "vs" else "⚡", 0.3, "spin-in")
        self.sfx.append((0.3, "boom", 0.3))
        return (f"<div class=cmp>{btitle(self)}"
                f"<div class=cols><div class='ccol l'>{el('div', 'chead', lh, 0.15, 'drop')}{col(L.get('items', []), self.kl, 'l')}</div>"
                f"{vs}<div class='ccol r'>{el('div', 'chead', rh, 0.2, 'drop')}{col(R.get('items', []), self.kr, 'r')}</div></div></div>")


class Timeline(Block):
    kind = "timeline"

    def plan(self):
        self.k0 = self.say(self.b["say"]) if self.b.get("say") else None
        self.ks = [self.say(e.get("say") or f"{e.get('year', '')}, {split_pair(e.get('text', ''))[1]}")
                   for e in self.b.get("events", [])]

    def html(self):
        ev = self.b.get("events", [])
        n = max(1, len(ev))
        items = []
        for i, (e, k) in enumerate(zip(ev, self.ks)):
            x = 6 + 88 * (i + 0.5) / n
            up = i % 2 == 0
            t = self.t(k)
            items.append(el("div", f"tdot", "", t, "pop", style=f"left:{x}%"))
            items.append(el("div", f"tev {'up' if up else 'dn'}",
                            f"<div class=ty>{H.escape(str(e.get('year', '')))}</div><div class=tt>{rich(split_pair(e.get('text', ''))[0])}</div>",
                            t + 0.1, "rise" if up else "drop", style=f"left:{x}%"))
            self.sfx.append((t, "pop", 0.3))
        return (f"<div class=tl>{btitle(self)}"
                f"<div class=tline data-t='0.2' data-fx='grow-x' data-dur='{a(min(1.5, self.D / 3))}'></div>{''.join(items)}</div>")


class Table(Block):
    kind = "table"

    def plan(self):
        self.k0 = self.say(self.b["say"]) if self.b.get("say") else None
        self.rows = []
        for r in self.b.get("rows", []):
            if isinstance(r, dict):
                self.rows.append((r.get("cells", []), self.say(r["say"]) if r.get("say") else None))
            else:
                self.rows.append((r, None))

    def html(self):
        cols = self.b.get("cols", [])
        hi = self.b.get("highlight")
        hi = {hi} if isinstance(hi, int) else set(hi or [])
        head = "".join(f"<th>{rich(c)}</th>" for c in cols)
        body, n = [], len(self.rows)
        base = self.t(self.k0, 0.4) if self.k0 is not None else 0.4
        span = max(0.5, (self.D - base - 1.0))
        for i, (cells, k) in enumerate(self.rows):
            t = self.t(k) if k is not None else base + span * i / max(1, n) * 0.6
            cls = "hi" if i in hi else ""
            body.append(f"<tr class='{cls}' data-t='{a(t)}' data-fx='slide-l'>" + "".join(f"<td>{rich(c)}</td>" for c in cells) + "</tr>")
            self.sfx.append((t, "pop", 0.22))
        return (f"<div class=tbl>{btitle(self)}"
                f"<table><thead data-t='0.2' data-fx='drop'><tr>{head}</tr></thead><tbody>{''.join(body)}</tbody></table>"
                f"{el('div', 'note', rich(split_pair(self.b['note'])[0]), self.D - 1.6, 'rise') if self.b.get('note') else ''}</div>")


class Chart(Block):
    kind = "chart"

    def plan(self):
        self.k0 = self.say(self.b["say"]) if self.b.get("say") else None
        self.ks = [self.say(x["say"]) if x.get("say") else None for x in self.b.get("bars", [])]

    def html(self):
        bars = self.b.get("bars", [])
        vals = [float(x.get("value", 0)) for x in bars]
        top = max(vals or [1]) * 1.12 or 1
        hi = self.b.get("highlight")
        unit = H.escape(str(self.b.get("unit", "")))
        base = self.t(self.k0, 0.3) if self.k0 is not None else 0.3
        out = []
        for i, (x, v, k) in enumerate(zip(bars, vals, self.ks)):
            t = self.t(k) if k is not None else base + i * 0.45
            dec = 1 if abs(v - round(v)) > 1e-6 else 0
            cls = "bar hi" if i == hi else "bar"
            out.append(f"<div class=bcol><div class=bval data-count='{v}' data-dec='{dec}' data-from='{a(t)}' data-cd='0.9' data-t='{a(t)}' data-fx='fade'>0</div>"
                       f"<div class='{cls}' style='height:{v / top * 72:.1f}%' data-t='{a(t)}' data-fx='grow-y' data-dur='0.9'></div>"
                       f"<div class=blab>{rich(x.get('label', ''))}</div></div>")
            self.sfx.append((t, "rise_s", 0.3))
        return (f"<div class=chart>{el('div', 'btitle', rich(split_pair(self.b.get('title', ''))[0]) + (f' <small>({unit})</small>' if unit else ''), 0.05, 'slide-l')}"
                f"<div class=bars>{''.join(out)}</div>{el('div', 'note', rich(split_pair(self.b['note'])[0]), self.D - 1.8, 'rise') if self.b.get('note') else ''}</div>")


class Count(Block):
    kind = "count"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or f"{self.b.get('value')} {self.b.get('label', '')}")

    def html(self):
        v = str(self.b.get("value", "0"))
        num = float(re.sub(r"[^\d.]", "", v) or 0)
        dec = 1 if "." in v else 0
        comma = "," in v
        self.sfx += [(0.1, "rise_s", 0.4), (1.5, "boom", 0.45)]
        return (f"<div class=cnt>{el('div', 'cpre', rich(split_pair(self.b.get('prefix', ''))[0]), 0.05, 'drop')}"
                f"<div class=cbig data-count='{num}' data-dec='{dec}' data-comma='{int(comma)}' data-from='0.1' data-cd='1.4'"
                f" data-t='1.5' data-fx='punch'>0</div>"
                f"<div class=csuf>{H.escape(str(self.b.get('suffix', '')))}</div>"
                f"{el('div', 'clab', rich(split_pair(self.b.get('label', ''))[0]), 1.4, 'rise')}"
                f"<div class=burst data-t='1.5' data-fx='burst'></div>{stamp_html(self, 2.0)}</div>")


class Checklist(Block):
    kind = "checklist"

    def plan(self):
        self.k0 = self.say(self.b["say"]) if self.b.get("say") else None
        self.ks = [self.say(x) for x in self.b.get("items", [])]

    def html(self):
        out = []
        for i, (x, k) in enumerate(zip(self.b.get("items", []), self.ks)):
            t = self.t(k)
            out.append(el("div", "chk", f"<span class=box><svg viewBox='0 0 40 40'><path d='M8 21 L17 30 L33 10' pathLength=1 "
                                       f"data-t='{a(t + 0.35)}' data-fx='draw' data-dur='0.35'/></svg></span><span>{rich(split_pair(x)[0])}</span>",
                          t, "slide-l"))
            self.sfx += [(t, "pop", 0.22), (t + 0.4, "tick_ok", 0.4)]
        return (f"<div class=cl>{btitle(self)}"
                f"<div class=clist>{''.join(out)}</div></div>")


class Mnemonic(Block):
    kind = "mnemonic"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or f"ट्रिक याद कीजिए। {split_pair(self.b.get('trick', ''))[1]}")
        self.ks = [self.say(p.get("say") or f"{p.get('key', '')} से {split_pair(p.get('text', ''))[1]}")
                   for p in self.b.get("parts", [])]

    def html(self):
        parts = self.b.get("parts", [])
        tiles = []
        for i, (p, k) in enumerate(zip(parts, self.ks)):
            t = self.t(k)
            tiles.append(f"<div class=mt>{el('div', 'mkey', H.escape(str(p.get('key', ''))), t, 'drop')}"
                         f"{el('div', 'mtext', rich(split_pair(p.get('text', ''))[0]), t + 0.3, 'rise')}</div>")
            self.sfx.append((t, "boom", 0.25))
        trick = split_pair(self.b.get("trick", ""))[0]
        end = self.t(self.ks[-1], 1.0) if self.ks else 0.6
        self.sfx.append((end, "ding", 0.4))
        # the trick letters (e.g. EPCG) appear the moment they are first spoken and stay; the tiles explain each letter after
        return (f"<div class=mn>{el('div', 'btitle', '💡 ' + H.escape(split_pair(self.b.get('title', 'याद रखने की ट्रिक'))[0]), 0.05, 'slide-l')}"
                f"{el('div', 'mtrick', rich(trick), self.t(self.k0), 'pop')}"
                f"<div class=mtiles>{''.join(tiles)}</div></div>")


class Flip(Block):
    kind = "flip"

    def plan(self):
        self.k0 = self.say(self.b["say"]) if self.b.get("say") else None
        self.ks = []
        for c in self.b.get("cards", []):
            kf = self.say(c["front"])
            kb = self.say(c["back"])
            self.ks.append((kf, kb))

    def html(self):
        out = []
        for c, (kf, kb) in zip(self.b.get("cards", []), self.ks):
            out.append(f"<div class=fc data-t='{a(self.t(kf))}' data-fx='pop'><div class=fci data-t2='{a(self.t(kb, -0.2))}' data-fx2='flip'>"
                       f"<div class=ff>{rich(split_pair(c['front'])[0])}</div><div class=fb>{rich(split_pair(c['back'])[0])}</div></div></div>")
            self.sfx += [(self.t(kf), "pop", 0.25), (self.t(kb, -0.2), "swoosh", 0.3)]
        return (f"<div class=flipb>{btitle(self)}"
                f"<div class=fcs>{''.join(out)}</div></div>")


# ---------------- activity blocks (the viewer does something)


class Mcq(Block):
    kind = "mcq"

    def plan(self):
        b = self.b
        self.questions = 1
        qs, qsay = split_pair(b["q"])
        opts = [split_pair(o) for o in b["options"]]
        self.kq = self.say(qsay + " " + " ".join(f"ऑप्शन {l}, {o[1]}।" for l, o in zip(LETTERS_HI, opts)))
        self.kc = self.wait(float(self.ctx["meta"].get("countdown", 5)), True)
        i = "ABCD".index(b["answer"])
        self.ka = self.say(f"सही जवाब है ऑप्शन {LETTERS_HI[i]}, {opts[i][1]}।")
        self.kw = self.say(b["why"]) if b.get("why") else None

    def html(self):
        b = self.b
        i = "ABCD".index(b["answer"])
        ta = self.t(self.ka)
        self.score_at.append(ta)
        opts = []
        for j, o in enumerate(b["options"]):
            cls = "opt ok" if j == i else "opt"
            fx_after = f" data-t2='{a(ta)}' data-fx2='{'right' if j == i else 'dim'}'"
            opts.append(f"<div class='{cls}' data-t='{a(0.5 + j * 0.25)}' data-fx='slide-l'{fx_after}><b class=L>{'ABCD'[j]}</b>"
                        f"<span>{rich(split_pair(o)[0], False)}</span></div>")
        tc, dc = self.t(self.kc), self.lines[self.kc]["dur"]
        for s in range(int(dc)):
            self.sfx.append((tc + s, "tick", 0.45))
        self.sfx += [(0.1, "whoosh", 0.3), (ta, "ding", 0.5)]
        why = el("div", "why", "📌 " + rich(split_pair(b["why"])[0]), self.t(self.kw), "rise") if self.kw is not None else ""
        return (f"<div class=mcq><div class=qtag data-t='0.0' data-fx='drop'>❓ सवाल {self.ctx['qno']}</div>"
                f"{el('div', 'qq', rich(split_pair(b['q'])[0], False), 0.15, 'rise')}<div class=opts>{''.join(opts)}</div>{why}"
                f"{ring(tc, dc)}{stamp_html(self, ta + 0.4)}<div class=confetti data-t='{a(ta)}' data-fx='burst'></div></div>")


def ring(t, dur):
    return (f"<div class=ringw data-t='{a(t)}' data-fx='pop' data-out='{a(t + dur)}'><svg viewBox='0 0 120 120'><circle cx=60 cy=60 r=52 class=rbg />"
            f"<circle cx=60 cy=60 r=52 class=rfg pathLength=1 data-t='{a(t)}' data-fx='undraw' data-dur='{a(dur)}'/></svg>"
            f"<div class=rnum data-countdown='{a(dur)}' data-from='{a(t)}'>{int(math.ceil(dur))}</div></div>")


class Rapid(Block):
    kind = "rapid"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or "रैपिड फायर! हर सवाल के लिए सिर्फ़ तीन सेकंड।")
        secs = float(self.b.get("secs", 3))
        self.items = []
        for it in self.b.get("items", []):
            kq = self.say(it["q"])
            kw = self.wait(secs, True)
            ka = self.say(it["a"])
            self.items.append((it, kq, kw, ka))
        self.questions = len(self.items)

    def html(self):
        out = []
        n = len(self.items)
        for j, (it, kq, kw, ka) in enumerate(self.items):
            t0 = self.t(kq, -0.15)
            t1 = self.t(self.items[j + 1][1], -0.3) if j + 1 < n else self.D - 0.2
            tw, dw, ta = self.t(kw), self.lines[kw]["dur"], self.t(ka)
            self.score_at.append(ta)
            out.append(f"<div class=rq data-t='{a(t0)}' data-fx='zoom-in' data-out='{a(t1)}'><div class=rn>{j + 1}/{n}</div>"
                       f"<div class=rqt>{rich(split_pair(it['q'])[0], False)}</div>"
                       f"<div class=rbar><i data-t='{a(tw)}' data-fx='shrink' data-dur='{a(dw)}'></i></div>"
                       f"{el('div', 'ra', '✅ ' + rich(split_pair(it['a'])[0], False), ta, 'stamp')}</div>")
            self.sfx += [(t0, "whoosh", 0.3), (ta, "ding", 0.4)]
            for s in range(int(dw)):
                self.sfx.append((tw + s, "beat", 0.5))
        tout = self.T[self.items[0][1]] - 0.3 if self.items else self.D
        title = el("div", "rtitle", "⚡ " + H.escape(split_pair(self.b.get("title", "रैपिड फायर"))[0]), 0.0, "stamp",
                   extra=f' data-out="{a(tout)}"')
        return f"<div class=rapid>{title}{''.join(out)}</div>"


class Blank(Block):
    kind = "blank"

    def plan(self):
        self.questions = 1
        txt = split_pair(self.b["text"])[1].replace("___", " खाली जगह ")
        self.kq = self.say(self.b.get("say") or f"खाली जगह भरिए। {txt}")
        self.kc = self.wait(float(self.b.get("secs", 4)), True)
        self.ka = self.say(self.b.get("answer_say") or f"जवाब है, {split_pair(self.b['answer'])[1]}।")
        self.kw = self.say(self.b["why"]) if self.b.get("why") else None

    def html(self):
        show = rich(split_pair(self.b["text"])[0], False)
        ta = self.t(self.ka)
        self.score_at.append(ta)
        ans = rich(split_pair(self.b["answer"])[0], False)
        blank = (f"<span class=blank><span class=bans data-t='{a(ta)}' data-fx='reveal'>{ans}</span>"
                 f"<span class=scratch data-t='{a(ta)}' data-fx='scratch'>?</span></span>")
        show = show.replace("___", blank, 1) if "___" in show else show + " " + blank
        tc, dc = self.t(self.kc), self.lines[self.kc]["dur"]
        for s in range(int(dc)):
            self.sfx.append((tc + s, "tick", 0.45))
        self.sfx += [(0.0, "whoosh", 0.3), (ta, "ding", 0.5)]
        why = el("div", "why", "📌 " + rich(split_pair(self.b["why"])[0]), self.t(self.kw), "rise") if self.kw is not None else ""
        return (f"<div class=blk>{el('div', 'qtag', '✍️ खाली जगह भरो', 0.0, 'drop')}"
                f"{el('div', 'btext', show, 0.2, 'rise')}{why}{ring(tc, dc)}{stamp_html(self, ta + 0.5)}</div>")


class Spot(Block):
    kind = "spot"

    def plan(self):
        self.questions = 1
        self.kq = self.say(self.b.get("say") or f"इस लाइन में एक ग़लती है, ढूंढिए। {split_pair(self.b['wrong'])[1]}")
        self.kc = self.wait(float(self.b.get("secs", 4)), True)
        self.ka = self.say(self.b.get("answer_say") or
                           f"ग़लती है {split_pair(self.b['wrong_word'])[1]}। सही है {split_pair(self.b['right'])[1]}।")
        self.kw = self.say(self.b["why"]) if self.b.get("why") else None

    def html(self):
        ww = split_pair(self.b["wrong_word"])[0]
        ta = self.t(self.ka)
        self.score_at.append(ta)
        txt = H.escape(split_pair(self.b["wrong"])[0].replace("**", ""))
        rep = (f"<span class=ww>{H.escape(ww)}<i class=strike data-t='{a(ta)}' data-fx='grow-x'></i>"
               f"<span class=fix data-t='{a(ta + 0.5)}' data-fx='write'>{H.escape(split_pair(self.b['right'])[0])}</span></span>")
        txt = txt.replace(H.escape(ww), rep, 1)
        tc, dc = self.t(self.kc), self.lines[self.kc]["dur"]
        for s in range(int(dc)):
            self.sfx.append((tc + s, "heart", 0.5))
        self.sfx += [(0.0, "whoosh", 0.3), (ta, "buzz", 0.35), (ta + 0.5, "pencil_s", 0.4)]
        why = el("div", "why", "📌 " + rich(split_pair(self.b["why"])[0]), self.t(self.kw), "rise") if self.kw is not None else ""
        return (f"<div class=spot>{el('div', 'qtag warn', '🔍 ग़लती पकड़ो', 0.0, 'drop')}"
                f"<div class=stext data-t='0.2' data-fx='rise' data-t2='{a(tc)}' data-fx2='breathe'>{txt}</div>{why}{ring(tc, dc)}</div>")


class Odd(Block):
    kind = "odd"

    def plan(self):
        self.questions = 1
        opts = [split_pair(o) for o in self.b["options"]]
        self.kq = self.say(self.b.get("say") or "इनमें से कौन सा अलग है? " + ", ".join(o[1] for o in opts) + "।")
        self.kc = self.wait(float(self.b.get("secs", 4)), True)
        i = "ABCD".index(self.b["answer"])
        self.ka = self.say(self.b.get("answer_say") or f"अलग है {opts[i][1]}।")
        self.kw = self.say(self.b["why"]) if self.b.get("why") else None

    def html(self):
        i = "ABCD".index(self.b["answer"])
        ta = self.t(self.ka)
        self.score_at.append(ta)
        tiles = []
        for j, o in enumerate(self.b["options"]):
            tiles.append(f"<div class='otile{' odd' if j == i else ''}' data-t='{a(0.4 + j * 0.2)}' data-fx='pop' data-t2='{a(ta)}' "
                         f"data-fx2='{'oddout' if j == i else 'dim'}'>{rich(split_pair(o)[0], False)}</div>")
        tc, dc = self.t(self.kc), self.lines[self.kc]["dur"]
        for s in range(int(dc)):
            self.sfx.append((tc + s, "tick", 0.45))
        self.sfx += [(ta, "buzz", 0.3), (ta + 0.1, "ding", 0.4)]
        why = el("div", "why", "📌 " + rich(split_pair(self.b["why"])[0]), self.t(self.kw), "rise") if self.kw is not None else ""
        return (f"<div class=odd>{el('div', 'qtag', '🧩 कौन अलग है?', 0.0, 'drop')}<div class=otiles>{''.join(tiles)}</div>{why}{ring(tc, dc)}</div>")


class Match(Block):
    kind = "match"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or "मिलान कीजिए।")
        self.kc = self.wait(float(self.b.get("secs", 4)), True)
        self.ks = [self.say(p.get("say") if isinstance(p, dict) else f"{split_pair(p[0])[1]}, {split_pair(p[1])[1]}")
                   for p in self.b.get("pairs", [])]
        self.questions = 1

    def html(self):
        pairs = [(p["left"], p["right"]) if isinstance(p, dict) else (p[0], p[1]) for p in self.b.get("pairs", [])]
        n = len(pairs)
        rng = random.Random(self.ctx["meta"].get("title", "") + str(self.n))
        order = list(range(n))
        while n > 1 and any(o == i for i, o in enumerate(order)):
            rng.shuffle(order)
        rows_h = 130
        left = "".join(el("div", "mL", rich(split_pair(l)[0], False), 0.3 + i * 0.15, "slide-l") for i, (l, _) in enumerate(pairs))
        right = "".join(el("div", "mR", rich(split_pair(pairs[o][1])[0], False), 0.3 + i * 0.15, "slide-r") for i, o in enumerate(order))
        lines = []
        for i, k in enumerate(self.ks):
            j = order.index(i)
            y1, y2 = i * rows_h + rows_h / 2, j * rows_h + rows_h / 2
            t = self.t(k)
            lines.append(f"<path d='M0 {y1} C 160 {y1}, 160 {y2}, 320 {y2}' pathLength=1 data-t='{a(t)}' data-fx='draw' data-dur='0.5'/>")
            self.sfx.append((t, "pencil_s", 0.35))
        if self.ks:
            self.score_at.append(self.t(self.ks[-1]))
        tc, dc = self.t(self.kc), self.lines[self.kc]["dur"]
        for s in range(int(dc)):
            self.sfx.append((tc + s, "tick", 0.45))
        return (f"<div class=match>{el('div', 'qtag', '🔗 मिलान करो', 0.0, 'drop')}<div class=mgrid style='height:{n * rows_h}px'>"
                f"<div class=mcol>{left}</div><svg class=mlines viewBox='0 0 320 {n * rows_h}' preserveAspectRatio='none'>{''.join(lines)}</svg>"
                f"<div class=mcol>{right}</div></div>{ring(tc, dc)}</div>")


class Pause(Block):
    kind = "pause"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or "वीडियो रोकिए और सोचिए।")
        self.kc = self.wait(float(self.b.get("secs", 3)), True)
        self.k1 = self.say(self.b["reveal_say"]) if self.b.get("reveal_say") else None

    def html(self):
        tc, dc = self.t(self.kc), self.lines[self.kc]["dur"]
        for s in range(int(dc)):
            self.sfx.append((tc + s, "heart", 0.55))
        rv = el("div", "preveal", rich(split_pair(self.b["reveal"])[0]), self.t(self.k1), "stamp") if self.b.get("reveal") and self.k1 is not None else ""
        return (f"<div class=pause>{el('div', 'pbig', '⏸', 0.0, 'stamp')}{el('div', 'pq', rich(split_pair(self.b.get('q', 'सोचो...'))[0]), 0.3, 'rise')}"
                f"<div class=pulse data-t='{a(tc)}' data-fx='heartbeat' data-dur='{a(dc)}'></div>{rv}</div>")


class Poll(Block):
    kind = "poll"

    def plan(self):
        A, B = split_pair(self.b.get("a", "")), split_pair(self.b.get("b", ""))
        self.k0 = self.say(self.b.get("say") or f"{split_pair(self.b.get('q', ''))[1]} ए, {A[1]}, या बी, {B[1]}? कमेंट में लिखिए।")

    def html(self):
        A, B = split_pair(self.b.get("a", ""))[0], split_pair(self.b.get("b", ""))[0]
        self.sfx += [(0.3, "pop", 0.3), (0.6, "pop", 0.3)]
        return (f"<div class=poll>{el('div', 'pollq', rich(split_pair(self.b.get('q', ''))[0]), 0.0, 'rise')}"
                f"<div class=pbtns>{el('div', 'pbtn pa', '<b>A</b> ' + rich(A), 0.3, 'slide-l')}{el('div', 'pbtn pb', '<b>B</b> ' + rich(B), 0.6, 'slide-r')}</div>"
                f"{el('div', 'pc', '💬 कमेंट में लिखो: A या B', 1.0, 'rise')}<div class=hand data-t='1.3' data-fx='tap'>👆</div></div>")


class Trap(Block):
    kind = "trap"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or "सावधान! यहाँ बहुत लोग ग़लती करते हैं।")
        self.k1 = self.say(self.b["wrong"]) if self.b.get("wrong") else None
        self.k2 = self.say(self.b["right"]) if self.b.get("right") else None

    def html(self):
        self.sfx += [(0.0, "alarm", 0.35)]
        w = el("div", "citem bad", "❌ " + rich(split_pair(self.b["wrong"])[0]), self.t(self.k1), "slide-l") if self.k1 is not None else ""
        r = el("div", "citem good", "✅ " + rich(split_pair(self.b["right"])[0]), self.t(self.k2), "slide-r") if self.k2 is not None else ""
        if self.k1 is not None:
            self.sfx.append((self.t(self.k1), "buzz", 0.3))
        if self.k2 is not None:
            self.sfx.append((self.t(self.k2), "ding", 0.4))
        return (f"<div class=trap><div class=tband data-t='0' data-fx='slide-l' data-t2='0.4' data-fx2='shake'>⚠️ "
                f"{H.escape(split_pair(self.b.get('title', 'TRAP! यहाँ सब ग़लती करते हैं'))[0])}</div><div class=tw>{w}{r}</div>{stamp_html(self, self.t(self.k2, 0.6) if self.k2 is not None else 1.0)}</div>")


class Story(Block):
    kind = "story"

    def plan(self):
        self.ks = [self.say(ln.get("say") or ln.get("text", "")) for ln in self.b.get("lines", [])]

    def html(self):
        people = []
        for ln in self.b.get("lines", []):
            if ln.get("who") not in people:
                people.append(ln.get("who"))
        av = self.b.get("avatars", {})
        default_av = ["🧑‍🎓", "👨‍🏫", "👩‍🎓", "🧔"]
        img = self.ctx["img"](self) if self.b.get("image") else None
        out = []
        for i, (ln, k) in enumerate(zip(self.b.get("lines", []), self.ks)):
            side = people.index(ln.get("who")) % 2
            t = self.t(k)
            face = av.get(ln.get("who")) or default_av[people.index(ln.get("who")) % 4]
            nxt = self.t(self.ks[i + 2], -0.3) if i + 2 < len(self.ks) else None
            o = f' data-out="{a(nxt)}"' if nxt is not None else ""
            out.append(f"<div class='bub s{side}' data-t='{a(t)}' data-fx='{'slide-l' if side == 0 else 'slide-r'}'{o}>"
                       f"<span class=face>{face}</span><div class=bt><b>{H.escape(str(ln.get('who', '')))}</b>{rich(split_pair(ln.get('text', ''))[0])}</div></div>")
            self.sfx.append((t, "pop", 0.25))
        bg = f"<div class='frame big' data-cam='kb' data-dur='{a(self.D)}'><img class=full src='{img['full']}' style='opacity:1'></div>" if img else ""
        return (f"<div class='story{' withimg' if img else ''}'>{bg}"
                f"{btitle(self) if self.b.get('title') else ''}"
                f"<div class=bubs>{''.join(out)}</div></div>")


class Recap(Block):
    kind = "recap"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or "जल्दी से रिवीज़न कर लेते हैं।")
        self.ks = [self.say(x) for x in self.b.get("items", [])]

    def html(self):
        out = []
        for i, (x, k) in enumerate(zip(self.b.get("items", []), self.ks)):
            out.append(el("div", "rc", f"<span class=rcn>{i + 1}</span>{rich(split_pair(x)[0])}", self.t(k), "zoom-in"))
            self.sfx.append((self.t(k), "swoosh", 0.25))
        return (f"<div class=recap>{el('div', 'btitle', '🔁 ' + H.escape(split_pair(self.b.get('title', 'फटाफट रिवीज़न'))[0]), 0.0, 'slide-l')}"
                f"<div class=rcs>{''.join(out)}</div></div>")


class Cta(Block):
    kind = "cta"

    def plan(self):
        self.k0 = self.say(self.b.get("say") or split_pair(self.b.get("text", ""))[1])

    def html(self):
        qr = ""
        if self.b.get("link"):
            qr = f"<img class=qr src='{self.ctx['qr'](self.b['link'])}' data-t='0.6' data-fx='pop'>"
        self.sfx += [(0.0, "whoosh", 0.3), (0.6, "pop", 0.3)]
        return (f"<div class=cta>{el('div', 'ctat', rich(split_pair(self.b.get('title', ''))[0]), 0.1, 'drop')}"
                f"{el('div', 'ctax', rich(split_pair(self.b.get('text', ''))[0]), 0.4, 'rise')}{qr}"
                f"{el('div', 'ctal', H.escape(str(self.b.get('link', ''))), 0.8, 'rise') if self.b.get('link') else ''}</div>")


class Outro(Block):
    kind = "outro"

    def plan(self):
        m = self.ctx["meta"]
        q = self.ctx["total_q"]
        self.k0 = self.say(m.get("outro") or (f"{q} में से कितने सही हुए? कमेंट में अपना स्कोर लिखिए। " if q else "")
                           + "ऐसे ही वीडियो के लिए Target1st को सब्सक्राइब कीजिए।")

    def html(self):
        q = self.ctx["total_q"]
        self.sfx += [(0.0, "riser", 0.3), (0.8, "boom", 0.35), (1.6, "ding", 0.3)]
        score = (f"<div class=oscore data-t='0.2' data-fx='stamp'>🏆 आपका स्कोर: <b>? / {q}</b></div>"
                 f"{el('div', 'osub', '💬 कमेंट में लिखो', 0.8, 'rise')}") if q else ""
        tg = H.escape(self.ctx["meta"].get("telegram", "Telegram: @Target1stsupport"))
        return (f"<div class=outro>{score}<div class=subbtn data-t='1.2' data-fx='pop' data-t2='1.9' data-fx2='press'>🔔 SUBSCRIBE</div>"
                f"{el('div', 'tg', tg, 1.6, 'rise')}</div>")


BLOCKS = {c.kind: c for c in (Hook, Level, Sketch, Callout, Points, Flow, Compare, Timeline, Table, Chart, Count, Checklist,
                              Mnemonic, Flip, Mcq, Rapid, Blank, Spot, Odd, Match, Pause, Poll, Trap, Story, Recap, Cta)}
ALIASES = {"quiz": "mcq", "picture": "sketch", "zoom": "callout", "steps": "flow", "vs": "compare", "myth": "compare",
           "bars": "chart", "number": "count", "tick": "checklist", "trick": "mnemonic", "cards": "flip",
           "rapidfire": "rapid", "fill": "blank", "mistake": "spot", "oddone": "odd"}
REQUIRED = {"sketch": ["title", "points"], "callout": [], "points": ["points"], "flow": ["steps"], "compare": ["left", "right"],
            "timeline": ["events"], "table": ["cols", "rows"], "chart": ["bars"], "count": ["value"], "checklist": ["items"],
            "mnemonic": ["parts"], "flip": ["cards"], "mcq": ["q", "options", "answer"], "rapid": ["items"],
            "blank": ["text", "answer"], "spot": ["wrong", "wrong_word", "right"], "odd": ["options", "answer"],
            "match": ["pairs"], "pause": [], "poll": ["q", "a", "b"], "trap": [], "story": ["lines"], "recap": ["items"],
            "cta": [], "hook": ["text"], "level": ["name"]}


# ------------------------------------------------------------------ checks (before any voice is spent)

def check(data):
    """Returns (errors, warnings). Errors stop the build before any voice credit is spent."""
    err, warn = [], []
    bl = data.get("blocks") or []
    if not bl:
        err.append("JSON has no blocks.")
    prev = None
    run = 0
    answers = []
    for n, b in enumerate(bl, 1):
        t = ALIASES.get(str(b.get("type", "")).lower(), str(b.get("type", "")).lower())
        if t not in BLOCKS:
            err.append(f"Block {n}: unknown type '{b.get('type')}'. Known: {', '.join(sorted(BLOCKS))}")
            continue
        b["type"] = t
        for f in REQUIRED.get(t, []):
            if not b.get(f):
                err.append(f"Block {n} ({t}): '{f}' is missing")
        if t in ("mcq", "odd"):
            if len(b.get("options", [])) != 4:
                err.append(f"Block {n} ({t}): needs exactly 4 options")
            if b.get("answer") not in list("ABCD"):
                err.append(f"Block {n} ({t}): answer must be A, B, C or D")
            else:
                answers.append(b["answer"])
        if t == "spot" and b.get("wrong_word") and split_pair(b["wrong_word"])[0] not in split_pair(b.get("wrong", ""))[0].replace("**", ""):
            err.append(f"Block {n} (spot): wrong_word '{b['wrong_word']}' is not in the wrong line")
        if t == "compare" and b.get("mode") not in (None, "vs", "myth", "dodont"):
            err.append(f"Block {n} (compare): mode must be vs, myth or dodont")
        for f in ("points", "items", "steps"):
            for p in b.get(f, []) or []:
                if isinstance(p, (str, dict)) and len(split_pair(p)[0]) > 80:
                    warn.append(f"Block {n} ({t}): on-screen text over 80 characters, will be small: {split_pair(p)[0][:40]}...")
        if len(b.get("points", []) or []) > 8:
            err.append(f"Block {n} ({t}): at most 8 points")
        run = run + 1 if t == prev else 1
        if run >= 3:
            warn.append(f"Block {n}: {run} '{t}' blocks in a row. Mix in another type, viewers get bored by repeats.")
        prev = t
    if answers and len(answers) >= 4 and max(answers.count(x) for x in "ABCD") > len(answers) * 0.5:
        warn.append("More than half of the quiz answers are the same letter.")
    acts = {"mcq", "rapid", "blank", "spot", "odd", "match", "pause", "poll"}
    gap = 0
    for n, b in enumerate(bl, 1):
        if b.get("type") in ("hook", "level"):
            continue
        gap = 0 if b.get("type") in acts else gap + 1
        if gap == 6:
            warn.append(f"Around block {n}: 6 blocks without any viewer activity (mcq / rapid / blank / spot / odd / match / poll).")
    return err, warn


# ------------------------------------------------------------------ pictures

def find_picture(ctx, blk):
    name = str(blk.b.get("image") or ctx.get("last_image") or "").strip()
    if not name:
        raise SystemExit(f"Block {blk.n} ({blk.kind}) needs an image (01, 02 ...).")
    ctx["last_image"] = name
    folder = ctx["img_folder"]
    key = Path(name).stem.lower() if Path(name).suffix.lower() in IMG_EXT else name.lower()
    files = [p for p in folder.iterdir() if p.suffix.lower() in IMG_EXT] if folder.is_dir() else []
    hit = [p for p in files if p.stem.lower() == key] or [p for p in files if re.match(re.escape(key) + r"(?!\d)", p.stem.lower())]
    if len(hit) != 1:
        raise SystemExit(f"Block {blk.n} ({blk.kind}): picture '{name}' not found (exactly one match needed) in {folder}.")
    return hit[0]


def prep_picture(path, out_dir):
    """Saves the picture trimmed (full colour) and its pencil lines (transparent PNG) for the drawing effect."""
    import cv2
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = hashlib.md5(str(path.resolve()).encode()).hexdigest()[:10]
    full, ink = out_dir / f"{tag}_full.jpg", out_dir / f"{tag}_ink.png"
    if full.exists() and ink.exists():
        return {"full": f"img/{full.name}", "ink": f"img/{ink.name}"}
    im = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if im is None:
        raise SystemExit(f"Cannot open the picture {path}")
    if im.ndim == 2:
        im = cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
    if im.shape[2] == 4:
        al = im[:, :, 3:].astype(np.float32) / 255
        im = (im[:, :, :3] * al + 255 * (1 - al)).astype(np.uint8)
    s = min(1.0, 1600 / im.shape[1])
    if s < 1:
        im = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    cv2.imwrite(str(full), im, [cv2.IMWRITE_JPEG_QUALITY, 92])
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    lines = (cv2.adaptiveThreshold(g, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 9) > 0) & (g < 215)
    rgba = np.zeros((*g.shape, 4), np.uint8)
    rgba[..., :3] = (g[..., None] * 0.45).astype(np.uint8)
    rgba[..., 3] = np.where(lines, 235, 0).astype(np.uint8)
    cv2.imwrite(str(ink), rgba)
    return {"full": f"img/{full.name}", "ink": f"img/{ink.name}"}


# ------------------------------------------------------------------ page (CSS + animation player)

def css(theme):
    bg, bg2, ink, sub, ac, ac2, card, cink, mk, good, bad = THEMES[theme]
    fonts = (ROOT / "assets" / "fonts").resolve()
    return f"""
@font-face{{font-family:Baloo;src:url('file://{fonts}/Baloo2.ttf')}}
@font-face{{font-family:NotoD;src:url('file://{fonts}/NotoSansDevanagari.ttf')}}
:root{{--bg:{bg};--bg2:{bg2};--ink:{ink};--sub:{sub};--ac:{ac};--ac2:{ac2};--card:{card};--cink:{cink};--mk:{mk};--good:{good};--bad:{bad}}}
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:1920px;height:1080px;overflow:hidden}}
body{{background:radial-gradient(1400px 900px at 20% 10%,var(--bg) 0%,var(--bg2) 100%);color:var(--ink);
 font-family:Baloo,NotoD,'Noto Sans Devanagari','Noto Color Emoji',sans-serif;position:relative}}
.bgdots{{position:absolute;inset:-80px;background-image:radial-gradient(color-mix(in srgb,var(--ink) 9%,transparent) 2.5px,transparent 3px);
 background-size:46px 46px;opacity:.6}}
.stage{{position:absolute;left:60px;right:60px;top:110px;bottom:var(--sb,150px);display:flex;flex-direction:column}}
.hud{{position:absolute;left:0;right:0;top:0;height:96px;display:flex;align-items:center;gap:18px;padding:0 44px;z-index:5}}
.logo{{font-weight:800;font-size:32px;background:var(--ac);color:#fff;padding:6px 20px;border-radius:14px;letter-spacing:.5px}}
.lv{{font-size:28px;font-weight:700;color:var(--sub);background:color-mix(in srgb,var(--card) 80%,transparent);padding:6px 18px;border-radius:12px}}
.qc{{margin-left:auto;font-size:30px;font-weight:800;background:var(--card);color:var(--cink);padding:6px 20px;border-radius:14px;box-shadow:0 4px 0 color-mix(in srgb,var(--ink) 15%,transparent)}}
.qc .qn{{display:inline-block;color:var(--ac)}}
.prog{{position:absolute;left:0;right:0;bottom:0;height:12px;background:color-mix(in srgb,var(--ink) 12%,transparent);z-index:6}}
.prog i{{position:absolute;left:0;top:0;bottom:0;background:linear-gradient(90deg,var(--ac),var(--ac2));border-radius:0 8px 8px 0}}
.prog s{{position:absolute;top:-6px;width:4px;height:24px;background:var(--ink);opacity:.35}}
.caps{{position:absolute;left:0;right:0;bottom:28px;height:104px;display:flex;justify-content:center;align-items:center;z-index:6}}
.cap{{position:absolute;max-width:1700px;text-align:center;background:rgba(14,22,44,.92);color:#fff;border-radius:20px;
 padding:12px 40px 16px;font-size:44px;font-weight:600;line-height:1.35;border-bottom:6px solid var(--ac2);opacity:0}}
.cap b{{color:#ffd166}}
.wipe{{position:absolute;inset:0;background:linear-gradient(110deg,var(--ac) 0 60%,var(--ac2) 60%);z-index:20}}
b.mk{{background:linear-gradient(transparent 58%,color-mix(in srgb,var(--mk) 70%,transparent) 58%) no-repeat;background-size:0% 100%;color:inherit;font-weight:800;padding:0 4px}}
.btitle{{font-size:62px;font-weight:800;line-height:1.2;color:var(--ink);margin-bottom:26px;display:flex;align-items:center;gap:14px}}
.btitle:before{{content:'';width:16px;height:58px;border-radius:8px;background:var(--ac)}}
.btitle small{{font-size:36px;color:var(--sub)}}
[data-t]{{opacity:0}}
[data-fx=draw],[data-fx=undraw],[data-fx=wipe],[data-fx=splash],[data-fx=grow-x],[data-fx=grow-y],[data-fx=shrink],[data-fx=scratch]{{opacity:1}}
/* intro, hook, level */
.introbox,.hook,.lvl,.outro,.cta,.pause,.poll,.cnt{{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;gap:24px}}
.tag{{font-size:34px;font-weight:700;background:var(--ac);color:#fff;border-radius:40px;padding:6px 30px}}
.bigt,.hookt{{font-size:104px;font-weight:800;line-height:1.15;max-width:1650px}}
.hookt{{font-size:96px}}
.w{{display:inline-block;margin:0 .14em}}
.chips{{display:flex;gap:26px}}
.chip{{display:flex;align-items:center;gap:12px;font-size:36px;font-weight:700;background:var(--card);color:var(--cink);padding:12px 28px;border-radius:20px;box-shadow:0 6px 0 color-mix(in srgb,var(--ink) 18%,transparent)}}
.chip .num{{font-size:48px;color:var(--ac);font-weight:800}}
.chip .e,.bigemo{{font-family:'Noto Color Emoji'}}
.bigemo{{font-size:150px;line-height:1}}
.hooks{{font-size:46px;color:var(--sub);font-weight:600;max-width:1500px}}
.lmap{{display:flex;align-items:center;gap:0;margin-top:20px}}
.lnode{{width:96px;height:96px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:40px;font-weight:800;
 background:var(--card);color:var(--sub);border:6px solid color-mix(in srgb,var(--ink) 20%,transparent)}}
.lnode.done{{background:var(--good);color:#fff;border-color:var(--good)}}
.lnode.cur{{background:var(--ac);color:#fff;border-color:var(--ac2);transform:scale(1.25)}}
.lpath{{width:110px;height:10px;background:color-mix(in srgb,var(--ink) 18%,transparent)}}
.lpath.done{{background:var(--good)}}
.lname{{font-size:24px;color:var(--sub);margin-top:10px;width:160px;text-align:center}}
.lcol{{display:flex;flex-direction:column;align-items:center;width:96px}}
.lvln{{font-size:72px;font-weight:800;color:#fff;background:var(--ac);padding:4px 46px;border-radius:24px;transform:rotate(-3deg)}}
.lvlname{{font-size:96px;font-weight:800}}
/* sketch + callout + story pictures */
.sk{{flex:1;display:flex;gap:40px;min-height:0}}
.frame{{position:relative;flex:0 0 1080px;background:#fff;border-radius:26px;overflow:hidden;box-shadow:0 14px 40px rgba(0,0,0,.18);border:6px solid #fff}}
.frame img{{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}}
.sk .frame .ink{{clip-path:inset(0 100% 0 0)}}
.sk .frame .full{{clip-path:circle(0% at 50% 50%)}}
.frame.big{{flex:1}}
.pencil{{position:absolute;top:40%;left:0;font-size:90px;font-family:'Noto Color Emoji';transform:translate(-20%,-80%) rotate(10deg)}}
.side{{flex:1;display:flex;flex-direction:column;min-width:0;position:relative}}
.shead{{font-size:54px;font-weight:800;line-height:1.2;color:var(--ac);border-bottom:6px solid var(--ac);padding-bottom:8px;margin-bottom:18px}}
.fstack{{position:relative;flex:1}}
.fpage{{position:absolute;inset:0;display:flex;flex-direction:column;gap:16px}}
.fact{{display:flex;gap:14px;align-items:flex-start;background:var(--card);color:var(--cink);border-radius:18px;padding:16px 22px;font-size:36px;font-weight:600;line-height:1.35;
 box-shadow:0 6px 0 color-mix(in srgb,var(--ink) 14%,transparent);border-left:10px solid var(--ac)}}
.ico{{font-family:'Noto Color Emoji';font-size:40px;line-height:1.2}}
.trick{{background:var(--mk);color:#2b2000;border-radius:18px;padding:16px 22px;font-size:36px;font-weight:800;line-height:1.35;transform:rotate(-1deg)}}
.trick b.mk{{background:none}}
.co{{flex:1;display:flex;flex-direction:column;position:relative;min-height:0}}
.ctitle{{font-size:52px;font-weight:800;margin-bottom:14px}}
.co .frame{{flex:1}}
.marks{{position:absolute;inset:0;pointer-events:none}}
.spotwrap{{position:absolute;transform:translate(-50%,-50%);width:440px;height:360px}}
.ring{{width:100%;height:100%;overflow:visible}}
.ring ellipse{{fill:none;stroke:var(--bad);stroke-width:4;stroke-linecap:round;stroke-dasharray:1;stroke-dashoffset:1}}
.lab.up{{bottom:auto;top:-50px}}
.lab{{position:absolute;left:50%;bottom:-40px;transform:translateX(-50%);white-space:nowrap;background:var(--bad);color:#fff;font-size:44px;font-weight:800;padding:8px 30px;border-radius:16px}}
/* points */
.pts,.flow,.cmp,.tl,.tbl,.chart,.cl,.mn,.flipb,.recap,.story{{flex:1;display:flex;flex-direction:column;min-height:0;position:relative}}
.plist{{flex:1;display:grid;grid-template-columns:1fr 1fr;gap:22px;align-content:center}}
.plist.n1,.plist.n2,.plist.n3{{grid-template-columns:1fr}}
.pcard{{display:flex;gap:18px;align-items:center;background:var(--card);color:var(--cink);border-radius:22px;padding:30px 36px;font-size:50px;font-weight:600;line-height:1.35;
 box-shadow:0 8px 0 color-mix(in srgb,var(--ink) 14%,transparent)}}
.pcard .ico{{font-size:66px}}
/* flow */
.fgrid{{flex:1;display:grid;align-content:center;row-gap:80px}}
.fbox{{background:var(--card);color:var(--cink);border-radius:22px;padding:34px 22px 28px;font-size:44px;font-weight:700;text-align:center;line-height:1.3;position:relative;
 box-shadow:0 8px 0 color-mix(in srgb,var(--ac) 45%,transparent);border:4px solid var(--ac)}}
.fnum{{position:absolute;top:-26px;left:50%;transform:translateX(-50%);width:52px;height:52px;border-radius:50%;background:var(--ac);color:#fff;font-size:30px;display:flex;align-items:center;justify-content:center}}
.farrow{{font-size:64px;color:var(--ac);display:flex;align-items:center;justify-content:center;font-weight:800}}
/* compare */
.cols{{flex:1;display:flex;gap:30px;align-items:flex-start}}
.ccol{{flex:1;display:flex;flex-direction:column;gap:18px}}
.chead{{font-size:48px;font-weight:800;text-align:center;padding:10px;border-radius:18px;background:var(--ac);color:#fff}}
.ccol.r .chead{{background:var(--ac2)}}
.citem{{position:relative;background:var(--card);color:var(--cink);border-radius:18px;padding:22px 28px;font-size:46px;font-weight:600;line-height:1.35;box-shadow:0 6px 0 color-mix(in srgb,var(--ink) 14%,transparent)}}
.citem.bad{{border-left:10px solid var(--bad)}}
.citem.good{{border-left:10px solid var(--good)}}
.strike{{position:absolute;left:12px;right:12px;top:50%;height:6px;background:var(--bad);border-radius:3px;transform-origin:left}}
.vs{{align-self:center;width:120px;height:120px;border-radius:50%;background:var(--ink);color:var(--bg);display:flex;align-items:center;justify-content:center;font-size:50px;font-weight:800;flex:0 0 120px}}
/* timeline */
.tl{{position:relative}}
.tline{{position:absolute;left:4%;right:4%;top:56%;height:12px;border-radius:6px;background:linear-gradient(90deg,var(--ac),var(--ac2));transform-origin:left}}
.tdot{{position:absolute;top:56%;width:44px;height:44px;margin:-16px 0 0 -22px;border-radius:50%;background:var(--card);border:8px solid var(--ac)}}
.tev{{position:absolute;width:380px;margin-left:-190px;text-align:center}}
.tev.up{{bottom:calc(44% + 46px)}}
.tev.dn{{top:calc(56% + 50px)}}
.ty{{font-size:56px;font-weight:800;color:var(--ac)}}
.tt{{font-size:38px;font-weight:600;line-height:1.3;background:var(--card);color:var(--cink);border-radius:16px;padding:10px 14px}}
/* table */
table{{width:100%;border-collapse:separate;border-spacing:0 14px;font-size:50px}}
th{{background:var(--ac);color:#fff;font-weight:800;padding:18px 28px;text-align:left}}
th:first-child{{border-radius:16px 0 0 16px}} th:last-child{{border-radius:0 16px 16px 0}}
td{{background:var(--card);color:var(--cink);padding:18px 28px;font-weight:600}}
td:first-child{{border-radius:16px 0 0 16px}} td:last-child{{border-radius:0 16px 16px 0}}
tr.hi td{{background:var(--mk);color:#2b2000;font-weight:800}}
.note{{font-size:34px;color:var(--sub);margin-top:14px;font-weight:600}}
/* chart */
.bars{{flex:1;display:flex;gap:40px;align-items:flex-end;padding:0 40px 10px;min-height:0}}
.bcol{{flex:1;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center}}
.bar{{width:100%;max-width:200px;border-radius:18px 18px 6px 6px;background:linear-gradient(var(--ac2),var(--ac));transform-origin:bottom}}
.bar.hi{{background:linear-gradient(#ffe066,#f4a259);box-shadow:0 0 0 6px var(--mk)}}
.bval{{font-size:52px;font-weight:800;margin-bottom:8px}}
.blab{{font-size:34px;font-weight:700;color:var(--sub);margin-top:10px;text-align:center}}
/* count */
.cbig{{font-size:260px;font-weight:800;line-height:1;color:var(--ac)}}
.cpre{{font-size:50px;font-weight:700;color:var(--sub)}}
.csuf{{font-size:70px;font-weight:800;margin-top:-20px}}
.clab{{font-size:56px;font-weight:700;max-width:1500px}}
.burst{{position:absolute;left:50%;top:45%;width:30px;height:30px;margin:-15px;border-radius:50%;box-shadow:0 0 0 0 var(--ac2)}}
/* checklist */
.clist{{flex:1;display:flex;flex-direction:column;justify-content:center;gap:18px}}
.chk{{display:flex;align-items:center;gap:24px;background:var(--card);color:var(--cink);border-radius:20px;padding:22px 30px;font-size:50px;font-weight:600;box-shadow:0 6px 0 color-mix(in srgb,var(--ink) 14%,transparent)}}
.box{{flex:0 0 72px;height:72px;border-radius:14px;border:5px solid var(--good);display:flex}}
.box svg{{width:100%;height:100%}}
.box path,.mlines path{{fill:none;stroke:var(--good);stroke-width:6;stroke-linecap:round;stroke-linejoin:round;stroke-dasharray:1;stroke-dashoffset:1}}
/* mnemonic */
.mtiles{{flex:1;display:flex;gap:26px;justify-content:center;align-items:center}}
.mt{{display:flex;flex-direction:column;align-items:center;gap:16px;width:260px}}
.mkey{{width:200px;height:200px;border-radius:32px;background:var(--ac);color:#fff;font-size:110px;font-weight:800;display:flex;align-items:center;justify-content:center;
 box-shadow:0 12px 0 color-mix(in srgb,var(--ac) 55%,#000)}}
.mtext{{font-size:46px;font-weight:700;text-align:center;line-height:1.3}}
.mtrick{{align-self:center;font-size:96px;letter-spacing:.12em;font-weight:800;background:var(--mk);color:#2b2000;padding:14px 64px;border-radius:24px;margin:6px 0 4px}}
/* flip cards */
.fcs{{flex:1;display:flex;gap:36px;justify-content:center;align-items:center;perspective:1600px}}
.fc{{width:440px;height:440px}}
.fci{{position:relative;width:100%;height:100%;transform-style:preserve-3d}}
.ff,.fb{{position:absolute;inset:0;backface-visibility:hidden;border-radius:28px;display:flex;align-items:center;justify-content:center;text-align:center;padding:30px;font-size:52px;font-weight:800;line-height:1.3}}
.ff{{background:var(--ac);color:#fff}}
.fb{{background:var(--card);color:var(--cink);transform:rotateY(180deg);border:6px solid var(--ac)}}
/* quiz-like */
.mcq,.blk,.spot,.odd,.match,.rapid,.trap{{flex:1;display:flex;flex-direction:column;position:relative;min-height:0}}
.qtag{{align-self:flex-start;font-size:36px;font-weight:800;background:var(--ac);color:#fff;padding:6px 26px;border-radius:30px;margin-bottom:18px}}
.qtag.warn{{background:var(--bad)}}
.qq{{font-size:64px;font-weight:800;line-height:1.3;margin-bottom:24px;max-width:1560px}}
.opts{{display:grid;grid-template-columns:1fr 1fr;gap:22px;max-width:1560px}}
.opt{{display:flex;align-items:center;gap:20px;background:var(--card);color:var(--cink);border-radius:20px;padding:26px 30px;font-size:52px;font-weight:600;border:5px solid transparent;
 box-shadow:0 6px 0 color-mix(in srgb,var(--ink) 14%,transparent)}}
.opt .L{{flex:0 0 64px;height:64px;border-radius:50%;background:color-mix(in srgb,var(--ac) 18%,var(--card));color:var(--ac);display:flex;align-items:center;justify-content:center;font-size:36px}}
.why{{margin-top:22px;font-size:44px;font-weight:600;line-height:1.35;background:color-mix(in srgb,var(--good) 14%,var(--card));color:var(--cink);border-radius:18px;padding:16px 24px;max-width:1560px}}
.ringw{{position:absolute;right:10px;top:-6px;width:150px;height:150px}}
.ringw svg{{width:100%;height:100%;transform:rotate(-90deg)}}
.rbg{{fill:var(--card);stroke:color-mix(in srgb,var(--ink) 15%,transparent);stroke-width:12}}
.rfg{{fill:none;stroke:var(--bad);stroke-width:12;stroke-linecap:round;stroke-dasharray:1;stroke-dashoffset:0}}
.rnum{{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:64px;font-weight:800;color:var(--bad)}}
.stamp{{position:absolute;right:30px;bottom:10px;font-size:34px;font-weight:800;color:var(--bad);border:6px solid var(--bad);border-radius:14px;padding:6px 22px;
 transform:rotate(-8deg);background:color-mix(in srgb,var(--card) 85%,transparent);z-index:3}}
.confetti{{position:absolute;left:50%;top:50%;width:20px;height:20px}}
.rtitle{{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:140px;font-weight:800;color:var(--ac)}}
.rq{{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:30px;text-align:center}}
.rn{{font-size:40px;font-weight:800;color:#fff;background:var(--ac2);padding:4px 26px;border-radius:30px}}
.rqt{{font-size:72px;font-weight:800;line-height:1.25;max-width:1600px}}
.rbar{{width:900px;height:22px;border-radius:12px;background:color-mix(in srgb,var(--ink) 14%,transparent);overflow:hidden}}
.rbar i{{display:block;height:100%;background:linear-gradient(90deg,var(--bad),var(--ac2));transform-origin:left}}
.ra{{font-size:66px;font-weight:800;color:var(--good)}}
.btext{{font-size:66px;font-weight:800;line-height:1.6;max-width:1600px;margin-top:40px}}
.blank{{position:relative;display:inline-block;min-width:300px;border-bottom:8px solid var(--ac);text-align:center;margin:0 10px}}
.bans{{color:var(--good)}}
.scratch{{position:absolute;inset:0 0 6px;background:repeating-linear-gradient(45deg,#b8b8b8 0 14px,#a3a3a3 14px 28px);color:#555;border-radius:12px;display:flex;align-items:center;justify-content:center}}
.stext{{font-size:62px;font-weight:700;line-height:1.7;max-width:1600px;margin-top:40px;background:var(--card);color:var(--cink);padding:30px 40px;border-radius:26px}}
.ww{{position:relative;display:inline-block}}
.fix{{position:absolute;left:50%;bottom:78%;transform:translateX(-50%) rotate(-4deg);color:var(--good);font-size:58px;white-space:nowrap;font-weight:800}}
.otiles{{flex:1;display:grid;grid-template-columns:1fr 1fr;gap:28px;align-content:center;max-width:1500px}}
.otile{{background:var(--card);color:var(--cink);border-radius:24px;padding:44px;font-size:62px;font-weight:800;text-align:center;box-shadow:0 8px 0 color-mix(in srgb,var(--ink) 14%,transparent);border:6px solid transparent}}
.otile.odd{{border-color:transparent}}
.mgrid{{display:flex;align-items:stretch;align-self:center;margin-top:10px}}
.mcol{{display:flex;flex-direction:column}}
.mL,.mR{{height:130px;display:flex;align-items:center}}
.mL>*,.mR>*{{}}
.mL{{justify-content:flex-end;text-align:right}}
.mL,.mR{{font-size:54px;font-weight:700;width:600px}}
.mL{{padding-right:10px}} .mR{{padding-left:10px}}
.mlines{{width:320px;overflow:visible}}
.mlines path{{stroke:var(--ac)}}
.pbig{{font-size:180px;line-height:1.3;height:240px;font-family:'Noto Color Emoji'}}
.pq{{font-size:70px;font-weight:800;max-width:1500px;line-height:1.3}}
.pulse{{position:absolute;left:50%;top:38%;z-index:-1;width:400px;height:400px;margin:-200px;border-radius:50%;border:10px solid var(--ac);opacity:0}}
.preveal{{font-size:72px;font-weight:800;color:var(--good);background:var(--card);padding:10px 50px;border-radius:24px}}
.pollq{{font-size:70px;font-weight:800;max-width:1600px;line-height:1.3}}
.pbtns{{display:flex;gap:50px}}
.pbtn{{font-size:52px;font-weight:800;padding:26px 60px;border-radius:30px;background:var(--ac);color:#fff;box-shadow:0 10px 0 color-mix(in srgb,var(--ac) 55%,#000)}}
.pbtn.pb{{background:var(--ac2);box-shadow:0 10px 0 color-mix(in srgb,var(--ac2) 55%,#000)}}
.pbtn b{{background:#fff;color:#1a1a1a;border-radius:50%;padding:0 18px;margin-right:12px}}
.pc{{font-size:44px;font-weight:700;color:var(--sub)}}
.hand{{position:absolute;left:72%;top:46%;font-size:110px;font-family:'Noto Color Emoji'}}
.tband{{align-self:stretch;font-size:60px;font-weight:800;color:#fff;background:repeating-linear-gradient(135deg,var(--bad) 0 40px,color-mix(in srgb,var(--bad) 80%,#000) 40px 80px);
 padding:20px 40px;border-radius:22px;text-align:center}}
.tw{{flex:1;display:flex;flex-direction:column;justify-content:center;gap:26px}}
.tw .citem{{font-size:46px;padding:26px 34px}}
.story.withimg .frame{{position:absolute;inset:0;opacity:.35}}
.bubs{{flex:1;position:relative;display:flex;flex-direction:column;justify-content:center;gap:24px}}
.bub{{display:flex;align-items:flex-end;gap:20px;max-width:1300px}}
.bub.s1{{align-self:flex-end;flex-direction:row-reverse}}
.face{{font-size:110px;font-family:'Noto Color Emoji';line-height:1}}
.bt{{background:var(--card);color:var(--cink);border-radius:30px;padding:26px 36px;font-size:50px;font-weight:600;line-height:1.35;box-shadow:0 8px 0 color-mix(in srgb,var(--ink) 14%,transparent)}}
.bub.s0 .bt{{border-bottom-left-radius:6px}} .bub.s1 .bt{{border-bottom-right-radius:6px;background:var(--ac);color:#fff}}
.bt b{{display:block;font-size:28px;opacity:.75}}
.rcs{{flex:1;display:grid;grid-template-columns:1fr 1fr;gap:20px;align-content:center}}
.rc{{display:flex;gap:18px;align-items:center;background:var(--card);color:var(--cink);border-radius:18px;padding:22px 28px;font-size:46px;font-weight:600}}
.rcn{{flex:0 0 54px;height:54px;border-radius:50%;background:var(--ac);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:800}}
.ctat{{font-size:84px;font-weight:800}}
.ctax{{font-size:46px;font-weight:600;color:var(--sub);max-width:1400px}}
.qr{{width:260px;height:260px;border-radius:20px;background:#fff;padding:14px}}
.ctal{{font-size:40px;font-weight:800;color:var(--ac)}}
.oscore{{font-size:96px;font-weight:800}}
.oscore b{{color:var(--ac)}}
.osub{{font-size:48px;color:var(--sub);font-weight:700}}
.subbtn{{font-size:70px;font-weight:800;color:#fff;background:#e62117;padding:18px 70px;border-radius:24px;box-shadow:0 10px 0 #8f130d}}
.tg{{font-size:44px;font-weight:700;color:var(--sub)}}
"""


PLAYER_JS = r"""
const FX = {
 'pop':[[{opacity:0,transform:'scale(.4)'},{opacity:1,transform:'scale(1.08)',offset:.7},{opacity:1,transform:'scale(1)'}],450,'cubic-bezier(.2,.8,.2,1)'],
 'slide-l':[[{opacity:0,transform:'translateX(-140px)'},{opacity:1,transform:'none'}],450,'cubic-bezier(.2,.8,.2,1)'],
 'slide-r':[[{opacity:0,transform:'translateX(140px)'},{opacity:1,transform:'none'}],450,'cubic-bezier(.2,.8,.2,1)'],
 'rise':[[{opacity:0,transform:'translateY(60px)'},{opacity:1,transform:'none'}],450,'cubic-bezier(.2,.8,.2,1)'],
 'drop':[[{opacity:0,transform:'translateY(-160px)'},{opacity:1,transform:'translateY(12px)',offset:.7},{opacity:1,transform:'none'}],550,'ease-out'],
 'fade':[[{opacity:0},{opacity:1}],400,'linear'],
 'zoom-in':[[{opacity:0,transform:'scale(1.6)'},{opacity:1,transform:'scale(1)'}],380,'cubic-bezier(.2,.8,.2,1)'],
 'stamp':[[{opacity:0,transform:'scale(2.6) rotate(-12deg)'},{opacity:1,transform:'scale(.92) rotate(-8deg)',offset:.75},{opacity:1,transform:'scale(1) rotate(-8deg)'}],380,'ease-in'],
 'spin-in':[[{opacity:0,transform:'scale(0) rotate(-200deg)'},{opacity:1,transform:'scale(1) rotate(0)'}],600,'cubic-bezier(.2,.8,.2,1.2)'],
 'glow':[[{opacity:0,transform:'scale(.6)',boxShadow:'0 0 0 0 transparent'},{opacity:1,transform:'scale(1.1)',boxShadow:'0 0 60px 20px var(--mk)',offset:.6},{opacity:1,transform:'scale(1)',boxShadow:'0 0 30px 6px var(--mk)'}],800,'ease-out'],
 'punch':[[{opacity:1,transform:'scale(1)'},{opacity:1,transform:'scale(1.25)',offset:.4},{opacity:1,transform:'scale(1)'}],450,'ease-out'],
 'write':[[{opacity:0,clipPath:'inset(0 100% 0 0)'},{opacity:1,clipPath:'inset(0 0 0 0)'}],600,'linear'],
 'grow-x':[[{opacity:1,transform:'scaleX(0)'},{opacity:1,transform:'scaleX(1)'}],350,'ease-out'],
 'grow-y':[[{opacity:1,transform:'scaleY(0)'},{opacity:1,transform:'scaleY(1)'}],350,'ease-out'],
 'shrink':[[{transform:'scaleX(1)'},{transform:'scaleX(0)'}],1000,'linear'],
 'draw':[[{strokeDashoffset:1,opacity:1},{strokeDashoffset:0,opacity:1}],500,'ease-in-out'],
 'undraw':[[{strokeDashoffset:0},{strokeDashoffset:1}],1000,'linear'],
 'wipe':[[{clipPath:'inset(0 100% 0 0)'},{clipPath:'inset(0 0 0 0)'}],1000,'linear'],
 'splash':[[{clipPath:'circle(0% at 45% 50%)'},{clipPath:'circle(80% at 45% 50%)'}],900,'ease-in'],
 'pencil':[[{opacity:1,left:'0%',top:'30%'},{opacity:1,left:'25%',top:'65%'},{opacity:1,left:'50%',top:'35%'},{opacity:1,left:'75%',top:'70%'},{opacity:1,left:'100%',top:'40%'},{opacity:0,left:'102%',top:'40%'}],1000,'linear'],
 'reveal':[[{opacity:0},{opacity:1}],200,'linear'],
 'scratch':[[{opacity:1,clipPath:'inset(0 0 0 0)'},{opacity:1,clipPath:'inset(0 0 0 100%)'}],500,'ease-in'],
 'burst':[[{opacity:1,boxShadow:'0 0 0 0 var(--ac2)'},{opacity:0,boxShadow:'0 0 0 260px transparent'}],700,'ease-out'],
 'heartbeat':[[{opacity:.0,transform:'scale(.6)'},{opacity:.7,transform:'scale(1)',offset:.3},{opacity:0,transform:'scale(1.3)'}],1000,'ease-out'],
 'tap':[[{opacity:1,transform:'translate(0,0)'},{opacity:1,transform:'translate(-30px,-30px) scale(.9)',offset:.5},{opacity:1,transform:'translate(0,0)'}],800,'ease-in-out'],
 'cap':[[{opacity:0,transform:'translateY(16px)'},{opacity:1,transform:'none'}],140,'ease-out'],
};
const ATT = {   // attention effects on something already visible
 'shake':[[{transform:'translateX(0)'},{transform:'translateX(-18px)'},{transform:'translateX(18px)'},{transform:'translateX(-12px)'},{transform:'translateX(10px)'},{transform:'translateX(0)'}],500,'linear'],
 'right':[[{transform:'scale(1)',borderColor:'transparent'},{transform:'scale(1.06)',borderColor:'var(--good)',background:'color-mix(in srgb,var(--good) 22%,var(--card))',offset:.5},{transform:'scale(1.03)',borderColor:'var(--good)',background:'color-mix(in srgb,var(--good) 22%,var(--card))'}],500,'ease-out'],
 'dim':[[{opacity:1},{opacity:.35}],400,'ease-out'],
 'oddout':[[{transform:'scale(1) rotate(0)',borderColor:'transparent'},{transform:'scale(1.12) rotate(-3deg)',borderColor:'var(--bad)',offset:.5},{transform:'scale(1.06) rotate(-2deg)',borderColor:'var(--bad)'}],500,'ease-out'],
 'flip':[[{transform:'rotateY(0)'},{transform:'rotateY(180deg)'}],600,'ease-in-out'],
 'press':[[{transform:'translateY(0)',boxShadow:'0 10px 0 #8f130d'},{transform:'translateY(10px)',boxShadow:'0 0 0 #8f130d',offset:.4},{transform:'translateY(0)',boxShadow:'0 10px 0 #555',background:'#606060'}],500,'ease-out'],
 'breathe':[[{transform:'scale(1)'},{transform:'scale(1.02)'},{transform:'scale(1)'}],1600,'ease-in-out'],
};
const anims = [];
function add(e, spec, t, dur, fill, iter, quiet){
  const a = e.animate(spec[0], {duration: dur || spec[1], easing: spec[2], fill: fill, delay: t*1000, iterations: iter || 1});
  a.pause(); anims.push([a, t, quiet ? -1 : t + (dur || spec[1]) / 1000 * (iter || 1)]);
}
function setup(cfg){
  document.querySelectorAll('[data-t],[data-t2]').forEach(e => {
    const fx = e.dataset.fx, t = +e.dataset.t, d = e.dataset.dur ? +e.dataset.dur * 1000 : 0;
    if (e.dataset.t !== undefined && FX[fx] && fx !== 'heartbeat') { add(e, FX[fx], t, d, 'both'); }
    if (e.dataset.fx2 && ATT[e.dataset.fx2]) {
      const f2 = e.dataset.fx2, t2 = +e.dataset.t2;
      add(e, ATT[f2], t2, 0, f2 === 'shake' || f2 === 'breathe' ? 'none' : 'forwards', f2 === 'breathe' ? 99 : 1);
    }
    if (e.dataset.out !== undefined) add(e, [[{opacity:1},{opacity:0}],300,'ease-in'], +e.dataset.out, 0, 'forwards');
    if (fx === 'slide-l' || fx === 'slide-r' || fx === 'pop' || fx === 'rise') {
      e.querySelectorAll('b.mk').forEach((b, i) => add(b, [[{backgroundSize:'0% 100%'},{backgroundSize:'100% 100%'}],500,'ease-out'], t + .45 + i*.25, 0, 'both'));
    }
    if (fx === 'heartbeat') add(e, FX.heartbeat, t, 1000, 'none', Math.max(1, Math.round(d/1000)));
  });
  document.querySelectorAll('.fpage').forEach(p => {});
  // the page-level "live" card: gently breathes while its line is spoken
  document.querySelectorAll('[data-live]').forEach(e => {
    const [s, en] = e.dataset.live.split('-').map(Number);
    if (en - s > 2.5) add(e, [[{transform:'scale(1)'},{transform:'scale(1.025)'},{transform:'scale(1)'}],2000,'ease-in-out'], s + .5, 2000, 'none', Math.max(1, Math.floor((en - s - .5) / 2)));
  });
  // transition in
  const w = document.querySelector('.wipe');
  if (w) add(w, [[{transform:'translateX(0)'},{transform:'translateX(115%)'}],420,'cubic-bezier(.7,0,.3,1)'], 0, 0, 'forwards');
  window.CFG = cfg;
}
function camAt(frame, t){
  const c = frame.dataset.cam;
  if (c === 'kb') { const D = +frame.dataset.dur || 10; const p = Math.min(1, t / D);
    return [50 + 6 * Math.sin(p * 2.2), 46 + 6 * p, 1.02 + 0.10 * p]; }
  const keys = JSON.parse(c); if (!keys.length) return [50, 50, 1];
  let cur = [50, 50, 1];
  for (const [kt, x, y, s] of keys) {
    if (t < kt) break;
    const p = Math.min(1, (t - kt) / 0.9), e = p < .5 ? 2*p*p : 1 - Math.pow(-2*p + 2, 2) / 2;
    cur = [cur[0] + (x - cur[0]) * e, cur[1] + (y - cur[1]) * e, cur[2] + (s - cur[2]) * e];
    if (p < 1) return cur;
    cur = [x, y, s];
  }
  return cur;
}
function fmt(v, dec, comma){ let s = v.toFixed(dec); if (comma) s = Number(s).toLocaleString('en-IN', {minimumFractionDigits: dec}); return s; }
function frameAt(t, prev){
  let moving = false;
  for (const [a, s, e] of anims) { a.currentTime = t * 1000; if (e >= prev - 0.001 && s <= t + 0.001) moving = true; }
  document.querySelectorAll('.frame[data-cam]').forEach(f => {
    const [x, y, s] = camAt(f, t); const inner = f.querySelectorAll('img');
    inner.forEach(im => { im.style.transformOrigin = x + '% ' + y + '%'; im.style.transform = 'scale(' + s.toFixed(4) + ')'; });
    moving = true;
  });
  document.querySelectorAll('.marks').forEach(m => { m.style.opacity = 1; });
  document.querySelectorAll('[data-count]').forEach(e => {
    const from = +e.dataset.from, d = +(e.dataset.cd || 1.2), v = +e.dataset.count;
    const p = Math.max(0, Math.min(1, (t - from) / d)), q = 1 - Math.pow(1 - p, 3);
    e.textContent = fmt(v * q, +(e.dataset.dec || 0), e.dataset.comma === '1');
    if (t >= from - .05 && t <= from + d + .05) moving = true;
  });
  document.querySelectorAll('[data-countdown]').forEach(e => {
    const from = +e.dataset.from, d = +e.dataset.countdown; const left = Math.max(0, d - Math.max(0, t - from));
    e.textContent = Math.max(1, Math.ceil(left - 1e-6));
  });
  document.querySelectorAll('[data-qn]').forEach(e => {
    const steps = JSON.parse(e.dataset.qn); let n = +e.dataset.base;
    for (const s of steps) if (t >= s) n++;
    if (e.textContent !== String(n)) { e.textContent = n; }
  });
  return moving;
}
"""


def page_html(theme, blk_html, hud, caps, wipe=True, sb=150):
    return (f"<!doctype html><meta charset=utf-8><style>{css(theme)}</style><body style='--sb:{sb}px'><div class=bgdots></div>"
            f"{hud}<div class=stage>{blk_html}</div>{caps}{'<div class=wipe></div>' if wipe else ''}"
            f"<script>{PLAYER_JS}</script>")


# ------------------------------------------------------------------ rendering (frames -> mp4)

def render_segment(job):
    """Runs in its own process: plays the HTML pages of some blocks frame by frame into one MP4 (no audio)."""
    from playwright.sync_api import sync_playwright
    import base64
    out, items = job["out"], job["items"]
    log = open(out + ".log", "w")
    ff = subprocess.Popen(["ffmpeg", "-y", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg", "-i", "-",
                           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", str(FPS), out],
                          stdin=subprocess.PIPE, stdout=log, stderr=log)
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome", args=["--allow-file-access-from-files"])
        except Exception:
            browser = p.chromium.launch(args=["--allow-file-access-from-files"])
        page = browser.new_page(viewport={"width": W, "height": HGT})
        cdp = page.context.new_cdp_session(page)
        for it in items:
            page.goto("file://" + it["html"])
            page.evaluate("document.fonts.ready")
            page.evaluate("cfg => setup(cfg)", {})
            last, prev = None, -1.0
            for f in range(it["frames"]):
                t = f / FPS
                moving = page.evaluate("([t, p]) => frameAt(t, p)", [t, prev])
                if moving or last is None:
                    r = cdp.send("Page.captureScreenshot", {"format": "jpeg", "quality": 90})
                    last = base64.b64decode(r["data"])
                ff.stdin.write(last)
                prev = t
            print(f"  block {it['n']} done ({it['frames']} frames)", flush=True)
        browser.close()
    ff.stdin.close()
    if ff.wait() != 0:
        raise RuntimeError("ffmpeg failed:\n" + Path(out + ".log").read_text()[-1500:])
    return out


# ------------------------------------------------------------------ audio

def synth(name):
    t = lambda d: np.arange(int(d * SR)) / SR
    rng = np.random.default_rng(len(name))
    if name == "boom":
        x = t(0.6)
        return (np.sin(2 * np.pi * (90 - 50 * x) * x) * np.exp(-x * 7) + 0.25 * rng.standard_normal(len(x)) * np.exp(-x * 30)) * 0.8
    if name == "buzz":
        x = t(0.35)
        return np.sign(np.sin(2 * np.pi * 140 * x)) * 0.25 * np.minimum(1, (0.35 - x) / 0.05) * np.minimum(1, x / 0.01)
    if name == "heart":
        x = t(0.5)
        b = lambda s: np.sin(2 * np.pi * 55 * (x - s)) * np.exp(-np.clip(x - s, 0, None) * 25) * (x >= s)
        return (b(0) + 0.7 * b(0.22)) * 0.9
    if name == "riser":
        x = t(1.2)
        return np.sin(2 * np.pi * (200 + 500 * x ** 2) * x) * 0.12 * (x / 1.2) + rng.standard_normal(len(x)) * 0.05 * (x / 1.2) ** 2
    if name == "beat":
        x = t(0.25)
        return np.sin(2 * np.pi * 70 * x) * np.exp(-x * 18) * 0.9 + rng.standard_normal(len(x)) * np.exp(-x * 60) * 0.2
    if name == "swoosh":
        x = t(0.35)
        n = np.convolve(rng.standard_normal(len(x)), np.ones(8) / 8, "same")
        return n * np.sin(np.pi * x / 0.35) ** 2 * 0.5
    if name == "rise_s":
        x = t(0.8)
        return np.sin(2 * np.pi * (300 + 600 * x) * x) * 0.1 * np.sin(np.pi * x / 0.8)
    if name == "tick_ok":
        x = t(0.18)
        return np.sin(2 * np.pi * 1600 * x) * np.exp(-x * 30) * 0.4
    if name == "alarm":
        x = t(0.9)
        return np.sin(2 * np.pi * np.where((x * 4).astype(int) % 2 == 0, 880, 660) * x) * 0.18 * np.minimum(1, (0.9 - x) / 0.1)
    if name == "pencil_s":
        x = t(0.6)
        n = np.diff(rng.standard_normal(len(x) + 1))
        return n * (0.5 + 0.5 * np.sin(2 * np.pi * 9 * x)) * 0.35 * np.minimum(1, (0.6 - x) / 0.1)
    return np.zeros(10)


def sounds(work):
    import topic
    snd = topic.effect_sounds(work)
    for n in ("boom", "buzz", "heart", "riser", "beat", "swoosh", "rise_s", "tick_ok", "alarm", "pencil_s"):
        snd[n] = synth(n)
    return snd


# ------------------------------------------------------------------ main

def build(bld, data, args):
    import topic
    meta = data["meta"]
    err, warn = check(data)
    for w in warn:
        print(f"::warning::{w}", flush=True)
    if err:
        raise SystemExit("JSON problems (nothing was voiced, no credits used):\n  " + "\n  ".join(err))
    provider = bld.pick(args.tts, meta.get("tts"), "edge", ["edge", "gemini", "sarvam"])
    out = Path(args.out)
    work = out / "work"
    for d in ("audio", "img", "wav", "pages"):
        (work / d).mkdir(parents=True, exist_ok=True)

    tmpl = str(meta.get("template", "concept")).lower()
    tinfo = TEMPLATES.get(tmpl, TEMPLATES["concept"])
    themes = meta.get("themes") or tinfo["themes"]
    themes = [themes] if isinstance(themes, str) else themes
    themes = [x for x in themes if x in THEMES] or ["paper"]
    seed = int(hashlib.md5(str(meta.get("title", "")).encode()).hexdigest(), 16)
    caps_on = meta.get("captions", True) not in (False, "false", "no", 0)

    raw = data["blocks"][:args.limit] if args.limit else data["blocks"]
    name = Path(args.json_file).stem.split(".done")[0]
    ctx = {"meta": meta, "tag": meta.get("tag") or tinfo["tag"], "img_folder": Path(meta.get("images") or f"topics/{name}"),
           "level_no": 0, "qno": 0, "total_q": 0, "stats": []}
    levels = [b.get("name", "") for b in raw if b.get("type") == "level"]

    # --- plan
    blocks = []
    intro = Intro({}, ctx, 0)
    blocks.append(intro)
    level_of = []
    qcount = 0
    pics = set()
    for n, b in enumerate(raw, 1):
        cls = BLOCKS[b["type"]]
        if b["type"] == "level":
            ctx["level_no"] += 1
        blk = cls(b, dict(ctx), n)
        blk.level = ctx["level_no"]
        if b["type"] in ("mcq",):
            ctx["qno"] = qcount + 1
            blk.ctx["qno"] = ctx["qno"]
        blk.plan()
        qcount += blk.questions
        if b.get("image"):
            pics.add(str(b["image"]))
        blocks.append(blk)
    ctx["total_q"] = qcount
    for blk in blocks:
        blk.ctx["total_q"] = qcount
    stats = []
    if pics:
        stats.append(("🖼️", len(pics), "चित्र"))
    if qcount:
        stats.append(("❓", qcount, "सवाल"))
    if levels:
        stats.append(("🏁", len(levels), "लेवल"))
    stats.append(("⏱️", 0, "मिनट"))
    ctx["stats"] = stats
    intro.ctx = ctx
    intro.plan()
    outro = Outro({}, ctx, len(blocks))
    outro.ctx = ctx
    outro.plan()
    blocks.append(outro)

    # --- pictures (checked before any voice is made)
    pic_cache = {}

    def img_for(blk):
        p = find_picture(ctx, blk)
        if p not in pic_cache:
            pic_cache[p] = prep_picture(p, work / "pages" / "img")
        return pic_cache[p]

    for blk in blocks:
        if blk.picture or blk.b.get("image"):
            img_for(blk)
    for blk in blocks:
        blk.ctx["img"] = img_for

    # --- steps for the voice engine
    styles = {**BLOCK_STYLE, **(meta.get("styles") or {})}
    steps = []
    for i, blk in enumerate(blocks):
        mode = "intro" if blk.kind == "intro" else "outro" if blk.kind == "outro" else "topic"
        state = {"mode": mode} if mode != "topic" else {"mode": "topic", "i": i}
        st_name = blk.b.get("style") or styles.get(blk.kind) or meta.get("style") or "calm"
        wrap = mood_wrap(st_name, str(meta.get("voice_mood", DEFAULT_MOOD)).lower())
        for k, ln in enumerate(blk.lines):
            if "silence" in ln:
                steps.append({"state": state, "silence": ln["silence"], "blk": i, "k": k})
            else:
                s = {"state": state, "say": ln["say"], "cap": ln["cap"], "keys": ln["keys"], "blk": i, "k": k}
                if wrap:
                    s["gwrap"] = wrap
                steps.append(s)
        steps.append({"state": state, "silence": float(meta.get("block_gap", 0.7)), "blk": i, "k": None, "tail": True})
    pron = meta.get("pronounce") or {}
    for st in steps:
        if "say" in st:
            st["say"] = bld.spoken(st["say"].replace("**", ""), pron).replace(bld.SAY0, "").replace(bld.SAY1, "")
    meta.setdefault("gemini_batch", 1)   # one block per call keeps each block's voice mood
    print(f"Block video: {len(blocks)} blocks, {qcount} questions, template {tmpl}, tts={provider}", flush=True)
    # rough length estimate before any voice credit is spent (Hindi ~2.5 words/s after the 1.15 speed-up)
    est = (sum(len(st["say"].split()) / 2.5 + 0.3 for st in steps if "say" in st)
           + sum(st["silence"] for st in steps if "silence" in st)) / 60
    print(f"Estimated length: about {est:.1f} min", flush=True)
    if tmpl != "update" and est < 7.5:
        print(f"::warning::This video will be only about {est:.1f} min. Aim for 8+ min: more blocks, 4-5 points per sketch, longer spoken lines.", flush=True)

    # --- voice
    asyncio.run(bld.tts_all(steps, meta, work, args.fake_tts, provider))
    gem = provider == "gemini" and not args.fake_tts
    speed = float(meta.get("gemini_speed", 1.15)) if gem else 1.0
    tempo = f",atempo={speed:.3f}" if speed != 1.0 else ""
    sq = float(meta.get("gemini_squeeze", 0.2)) if gem else 0
    squeeze = f",silenceremove=stop_periods=-1:stop_duration=0.45:stop_threshold=-50dB:stop_silence={sq:.2f}" if sq > 0 else ""
    pause = float(meta.get("pause", 0.3))
    for n, s in enumerate(steps):
        wav = work / "wav" / f"{n:04d}.wav"
        if "silence" in s:
            bld.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", f"{s['silence']:.3f}", str(wav)])
            s["pause"] = 0
        else:
            own = s.get("edge_fb")
            bld.run(["ffmpeg", "-y", "-i", str(s["mp3"]), "-af", f"{TRIM_SOFT}{'' if own else squeeze}{'' if own else tempo}{FADES},apad=pad_dur={pause:.3f}",
                     "-ar", str(SR), "-ac", "1", str(wav)])
            s["pause"] = pause
        s["wav"], s["dur"] = wav, bld.probe(wav)
        if "say" in s and s["dur"] < 0.3:
            raise SystemExit(f"Voice clip came out empty for: {s['say'][:60]}")
    # each block at least 3.5 s (its entrance animations need the time)
    for i, blk in enumerate(blocks):
        mine = [s for s in steps if s["blk"] == i]
        short = 3.5 - sum(s["dur"] for s in mine)
        if short > 0:
            tail = mine[-1]
            tail["silence"] = tail["dur"] = tail["dur"] + short
            bld.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono", "-t", f"{tail['dur']:.3f}", str(tail["wav"])])
    t = 0.0
    for s in steps:
        s["t"] = t
        t += s["dur"]
    total = t
    lst = work / "audio.txt"
    lst.write_text("\n".join(f"file '{s['wav'].resolve()}'" for s in steps))
    bld.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(work / "audio.wav")])

    # --- timing per block (frame exact)
    for i, blk in enumerate(blocks):
        mine = [s for s in steps if s["blk"] == i]
        blk.start = mine[0]["t"]
        blk.f0 = round(blk.start * FPS)
        blk.f1 = round((mine[-1]["t"] + mine[-1]["dur"]) * FPS)
        blk.D = (blk.f1 - blk.f0) / FPS
        off = blk.f0 / FPS
        blk.T = [0.0] * len(blk.lines)
        for s in mine:
            if s["k"] is not None:
                blk.T[s["k"]] = s["t"] - off
                blk.lines[s["k"]]["dur"] = s["dur"] - s["pause"]
    stats[-1] = ("⏱️", max(1, round(total / 60)), "मिनट")

    # --- level map + HUD + captions + pages
    def levelmap(t, cur):
        if not levels:
            return ""
        parts = []
        for j, nm in enumerate(levels, 1):
            cls = "cur" if cur == j else "done" if cur and j < cur else ""
            parts.append(f"<div class=lcol data-t='{a(t + j * 0.15)}' data-fx='pop'><div class='lnode {cls}'>{j}</div>"
                         f"<div class=lname>{H.escape(split_pair(nm)[0][:18])}</div></div>")
            if j < len(levels):
                parts.append(f"<div class='lpath {'done' if cur and j < cur else ''}' style='margin-bottom:40px' data-t='{a(t + j * 0.15 + 0.1)}' data-fx='grow-x'></div>")
        return "<div class=lmap>" + "".join(parts) + "</div>"

    ctx["levelmap"] = levelmap
    for blk in blocks:
        blk.ctx["levelmap"] = levelmap
        blk.ctx["qr"] = lambda link, w=work: make_qr(link, w)

    pages = work / "pages"
    q_before = 0
    jobs = []
    level_marks = [blk.start / total * 100 for blk in blocks if blk.kind == "level"]
    for i, blk in enumerate(blocks):
        theme = themes[(seed + max(0, getattr(blk, "level", 0))) % len(themes)] if len(themes) > 1 else themes[0]
        inner = blk.html()
        # HUD: logo, level name, question counter, progress
        lvname = levels[blk.level - 1] if getattr(blk, "level", 0) and levels else ""
        qn = (f"<div class=qc>❓ <span class=qn data-qn='{json.dumps([round(x, 3) for x in blk.score_at])}' data-base='{q_before}'>{q_before}</span>/{qcount}</div>"
              if qcount and blk.kind not in ("intro", "outro") else "")
        p0, p1 = blk.start / total * 100, (blk.start + blk.D) / total * 100
        prog = (f"<div class=prog><i style='width:{p0:.2f}%' data-t='0' data-fx='none'></i>"
                + "".join(f"<s style='left:{x:.2f}%'></s>" for x in level_marks) + "</div>")
        prog = prog.replace("data-t='0' data-fx='none'", f"data-prog='{p0:.3f},{p1:.3f}'")
        hud = (f"<div class=hud><div class=logo>Target1st</div>"
               + (f"<div class=lv>LEVEL {blk.level} · {H.escape(split_pair(lvname)[0])}</div>" if lvname else
                  f"<div class=lv>{H.escape(ctx['tag'])}</div>")
               + f"{qn}</div>{prog}")
        q_before += blk.questions
        caps = ""
        if caps_on:
            items = []
            for k, ln in enumerate(blk.lines):
                if "say" not in ln or not ln.get("cap"):
                    continue
                parts = topic.chunks(ln["cap"].replace("**", ""), int(meta.get("caption_chars", 58)))
                span = max(0.3, ln["dur"])
                tot = sum(len(x) for x in parts) or 1
                tt = blk.T[k]
                for j, part in enumerate(parts):
                    d = span * len(part) / tot
                    body = H.escape(part)
                    for key in ln.get("keys", []):
                        body = body.replace(H.escape(key), f"<b>{H.escape(key)}</b>")
                    items.append(f"<div class=cap data-t='{a(tt)}' data-fx='cap' data-out='{a(tt + d - 0.05)}'>{body}</div>")
                    tt += d
            caps = "<div class=caps>" + "".join(items) + "</div>"
        doc = page_html(theme, inner, hud, caps, wipe=i > 0, sb=150 if caps_on else 40)
        # progress bar grows a little during the block
        doc = doc.replace("</script>", f"""
document.querySelectorAll('[data-prog]').forEach(e=>{{const [a,b]=e.dataset.prog.split(',').map(Number);
  add(e,[[{{width:a+'%'}},{{width:b+'%'}}],1000,'linear'],0,{blk.D * 1000:.0f},'both',1,true);}});</script>""")
        f = pages / f"b{i:03d}.html"
        f.write_text(doc, encoding="utf-8")
        jobs.append({"html": str(f.resolve()), "frames": blk.f1 - blk.f0, "n": i + 1})

    # --- sound effects + music
    snd = sounds(work)
    track = np.zeros(int(total * SR) + SR * 2)
    vol = float(meta.get("sfx_volume", 1.0))
    if meta.get("sfx", True) not in (False, "false"):
        for blk in blocks:
            evs = list(blk.sfx)
            if blk.kind != "intro":
                evs.append((0.0, "whoosh", 0.3))
            for tt, nm, v in evs:
                x = snd.get(nm)
                if x is None:
                    continue
                st = int((blk.f0 / FPS + tt) * SR)
                if st < 0 or st >= len(track):
                    continue
                x = x[:len(track) - st]
                track[st:st + len(x)] += x * v * vol
    topic.write_wav(work / "sfx.wav", track)
    mix = mix_audio(bld, meta, work, total)

    # --- frames -> video (2 workers)
    nw = max(1, min(int(meta.get("render_workers", os.cpu_count() or 2)), 4, len(jobs)))
    total_frames = sum(j["frames"] for j in jobs)
    groups, cur, acc = [], [], 0
    for j in jobs:
        cur.append(j)
        acc += j["frames"]
        if acc >= total_frames / nw * (len(groups) + 1) and len(groups) < nw - 1:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    segs = [{"out": str((work / f"seg{g}.mp4").resolve()), "items": it} for g, it in enumerate(groups)]
    print(f"Rendering {total_frames} frames with {len(segs)} worker(s)...", flush=True)
    with ProcessPoolExecutor(len(segs)) as ex:
        list(ex.map(render_segment, segs))
    seglist = work / "segs.txt"
    seglist.write_text("\n".join(f"file '{s['out']}'" for s in segs))
    mp4 = out / "video.mp4"
    bld.run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(seglist), "-i", str(mix), "-map", "0:v", "-map", "1:a",
             "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-t", f"{total:.3f}", "-movflags", "+faststart", str(mp4)])
    timeline = [(s["t"], s["dur"] - s["pause"], s["say"], bld.line_weight(s["say"]), bool(s.get("edge_fb")))
                for s in steps if "say" in s]
    bld.sync_report(mp4, total, timeline, meta)

    # --- description with chapters
    title = f'{split_pair(meta.get("title", ""))[0]} | {ctx["tag"]} | {meta.get("channel", "Target1st")}'
    desc = [title, "", "Chapters:", "0:00 Intro"]
    for blk in blocks[1:-1]:
        if blk.kind in ("level",) or (not levels and blk.kind in ("sketch", "points", "flow", "compare", "table", "chart", "timeline")):
            nm = split_pair(blk.b.get("name") or blk.b.get("title") or blk.kind)[0].replace("**", "")
            desc.append(f"{bld.fmt_time(blk.start)} {nm}")
    if len(desc) > 4:
        desc.append(f"{bld.fmt_time(blocks[-1].start)} Outro")
    (out / "description.txt").write_text("\n".join(desc), encoding="utf-8")
    if total < 480 and not args.limit:
        print(f"::warning::This video is {bld.fmt_time(total)} long. Mid-roll ads need 8:00+: add blocks.")
    print(f"Done: {mp4}  ({bld.fmt_time(total)} long)")


def make_qr(link, work):
    import segno
    f = work / "pages" / "img" / f"qr_{hashlib.md5(link.encode()).hexdigest()[:8]}.png"
    f.parent.mkdir(parents=True, exist_ok=True)
    if not f.exists():
        segno.make(link, error="m").save(str(f), scale=12, border=1)
    return f"img/{f.name}"


def mix_audio(bld, meta, work, total):
    import topic
    out = work / "mix.wav"
    cmd = ["ffmpeg", "-y", "-i", str(work / "audio.wav"), "-i", str(work / "sfx.wav")]
    music = None
    if meta.get("music", True) is not False:
        folder = ROOT / "assets" / "music"
        own = sorted(p for p in folder.glob("*") if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".ogg", ".aac")) if folder.is_dir() else []
        if own:
            music = own[int(hashlib.md5(str(meta.get("title", "")).encode()).hexdigest(), 16) % len(own)]
        else:
            music = work / "tune.wav"
            topic.compose_music(music)
    if music:
        mv = float(meta.get("music_volume", 0.3))
        cmd += ["-stream_loop", "-1", "-i", str(music)]
        fc = (f"[0:a]aresample={SR},asplit[v][key];"
              f"[2:a]aresample={SR},aformat=channel_layouts=mono,loudnorm=I=-20:TP=-3,aresample={SR},volume={mv},"
              f"atrim=0:{total:.3f},afade=t=in:d=1,afade=t=out:st={max(0, total - 2):.3f}:d=2[m];"
              f"[m][key]sidechaincompress=threshold=0.03:ratio=3:attack=40:release=500[duck];"
              f"[v][1:a][duck]amix=inputs=3:duration=first:normalize=0,alimiter=limit=0.95[a]")
    else:
        fc = "[0:a][1:a]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]"
    bld.run(cmd + ["-filter_complex", fc, "-map", "[a]", "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", str(out)])
    return out
