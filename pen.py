"""Pen annotations for the long (YouTube) videos: one underline or highlight over 30-50% of the middle of each
question and point, 50-50 strike, circle + tick on the answer, and a new light theme for every third of the video
(royal, then classic, then sapphire). meta "pen": false = old look. A question's "mark" field picks the words."""
import hashlib
import math
import random
import re

ROTATE = ["royal", "classic", "sapphire"]   # the old fixed order: first, middle, last third
# Looks a long video may use. Night is left out (dark page: the pen would not show). Each video gets 3 different ones,
# picked from its title, so a rebuild looks the same but different videos look different.
POOL = ["classic", "royal", "sapphire", "card", "paper", "sunrise", "split", "bold", "omr"]
SHARE = (0.30, 0.50)   # part of the text one stroke covers
DRAW = 0.45    # seconds one pen stroke takes
LAG = 0.20     # pen starts this long after the word is heard
STEP = 0.1     # one picture per 0.1 s while the pen moves
CUT_SECS = 1.1  # silent moment in which the two wrong options are struck

_STRIP = "?,।.:;!()[]\"'“”‘’…"


def clean(w):
    return w.strip(_STRIP).lower()


def _span_of(words, phrase):
    p = [clean(x) for x in str(phrase).split()]
    w = [clean(x) for x in words]
    for i in range(len(w) - len(p) + 1):
        if p and w[i:i + len(p)] == p:
            return i, i + len(p) - 1
    return None


def middle_mark(text):
    """[(kind, first word, last word)]: one stroke on 30-50% of the words, around the middle. Underline or
    highlight and a small shift are random, but the same text always gets the same mark."""
    n = len(str(text).split())
    if not n:
        return []
    rnd = random.Random(hashlib.md5(str(text).encode("utf-8")).hexdigest())
    low, high = max(1, math.ceil(n * SHARE[0])), max(1, int(n * SHARE[1]))
    size = min(n, rnd.randint(low, max(low, high)))
    start = max(0, min(n - size, (n - size) // 2 + rnd.choice((-1, 0, 1))))
    return [(rnd.choice(("hl", "ul")), start, start + size - 1)]


def question_marks(text, mark=None):
    """A hand-given mark field wins; otherwise the one middle stroke."""
    if mark:
        words = str(text).split()
        found = [_span_of(words, m) for m in ([mark] if isinstance(mark, str) else mark)]
        out = [("hl", a, b) for a, b in (f for f in found if f)]
        if out:
            return sorted(out, key=lambda m: m[1])
    return middle_mark(text)


def cut_options(q):
    """Two random wrong options (same every build). The third wrong one is never struck, so the end stays open."""
    ans = "ABCD".index(q["answer"].strip().upper())
    wrong = [k for k in range(4) if k != ans]
    rnd = random.Random(hashlib.md5(str(q["q"]).encode("utf-8")).hexdigest())
    return rnd.sample(wrong, 2)


def head_line(meta):
    if meta.get("head"):
        return str(meta["head"])
    m = re.match(r"\s*MEGA REVISION\b.*?-\s*(\d+)\s*$", str(meta.get("subtitle", "")), re.I)
    return f"MEGA REVISION PRACTICE SET - {m.group(1)}" if m else ""


def looks(meta):
    """The three looks of a long video. meta "themes": ["card", "paper", "omr"] sets them by hand (1 to 3 names);
    meta "look": "classic" = the old royal, classic, sapphire; otherwise 3 different looks from POOL, picked by title."""
    named = [str(x).strip().lower() for x in (meta.get("themes") or []) if str(x).strip().lower() in POOL]
    if named:
        return (named * 3)[:3]
    if str(meta.get("look", "random")).strip().lower() in ("classic", "fixed", "old"):
        return ROTATE
    rnd = random.Random("look|" + str(meta.get("title", "")) + "|" + str(meta.get("subtitle", "")))
    return rnd.sample(POOL, 3)


def themes_for(meta, steps, n_questions):
    """Theme of every step: the three thirds of the video use the three looks of looks(meta)."""
    seq = looks(meta)
    out, last = [], seq[0]
    for s in steps:
        st = s["state"]
        if st["mode"] == "outro":
            last = seq[-1]
        elif st["mode"] not in ("hook", "intro") and st.get("i"):
            last = seq[min(2, (st["i"] - 1) * 3 // max(1, n_questions))]
        out.append(last)
    return out


# ------------------------------------------------------------ timing: list of marks with their progress 0..1

def strokes(marks, group, starts):
    """marks + start second of each -> [(start, mark dict)]"""
    return [(t, {"t": k, "g": group, "a": a, "b": b}) for t, (k, a, b) in zip(starts, marks)]


def events(timed, dur, done=()):
    """[(second, fx)] for one step: `done` stays drawn, `timed` [(start, mark)] is drawn over DRAW seconds."""
    times = {0.0}
    for t0, _ in timed:
        t0 = max(0.0, min(t0, dur - DRAW))
        times.update(round(t0 + k * STEP, 3) for k in range(int(DRAW / STEP) + 2))
    ev = []
    for t in sorted(x for x in times if x < dur):
        cur = [dict(m, p=1) for m in done]
        for t0, m in timed:
            p = (t - max(0.0, min(t0, dur - DRAW))) / DRAW
            if p > 0:
                cur.append(dict(m, p=round(min(1.0, p), 2)))
        ev.append((t, {"pen": cur}))
    return ev


DRAW_JS = """(items) => {
  const NS = 'http://www.w3.org/2000/svg';
  let s = document.getElementById('pen');
  if (s) s.remove();
  s = document.createElementNS(NS, 'svg');
  s.id = 'pen';
  s.setAttribute('style', 'position:fixed;left:0;top:0;z-index:5;mix-blend-mode:multiply');
  s.setAttribute('width', 1920); s.setAttribute('height', 1080);
  document.body.appendChild(s);
  const css = getComputedStyle(document.documentElement);
  const ink = (css.getPropertyValue('--pen') || '#d80000').trim();
  const path = (d, color, width, p, opacity) => {
    if (p <= 0) return;
    const e = document.createElementNS(NS, 'path');
    for (const [k, v] of Object.entries({d, fill: 'none', stroke: color, 'stroke-width': width, 'stroke-linecap': 'round',
        'stroke-linejoin': 'round', opacity: opacity || 1, pathLength: 1, 'stroke-dasharray': '1 2',
        'stroke-dashoffset': 1 - p})) e.setAttribute(k, v);
    s.appendChild(e);
  };
  for (const m of items) {
    if (m.t === 'hl' || m.t === 'ul') {
      const lines = [];
      for (let i = m.a; i <= m.b; i++) {
        const w = document.querySelector('.w[data-g="' + m.g + '"][data-i="' + i + '"]');
        if (!w) continue;
        const r = w.getBoundingClientRect();
        const l = lines.find(x => Math.abs(x.top - r.top) < r.height / 2);
        if (l) { l.left = Math.min(l.left, r.left); l.right = Math.max(l.right, r.right); }
        else lines.push({left: r.left, right: r.right, top: r.top, bottom: r.bottom, h: r.height});
      }
      lines.sort((x, y) => (y.right - y.left) - (x.right - x.left));
      lines.slice(0, 1).forEach(l => {
        const p = m.p;
        if (m.t === 'hl') path(`M${l.left + 4} ${l.top + l.h * .56} L${l.right - 4} ${l.top + l.h * .52}`, '#ffd400', l.h * .62, p, .45);
        else path(`M${l.left} ${l.bottom - 5} Q${(l.left + l.right) / 2} ${l.bottom + 7} ${l.right} ${l.bottom - 8}`, ink, 8, p);
      });
      continue;
    }
    const o = document.querySelector('.opt[data-o="' + m.o + '"]');
    if (!o) continue;
    const r = o.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
    if (m.t === 'strike') {
      path(`M${r.left + 28} ${y + 12} L${r.right - 50} ${y - 12}`, '#d80000', 9, m.p, .85);
      o.style.opacity = 1 - .45 * m.p;
    } else {
      const w = r.width / 2 + 10, h = r.height / 2 + 10;
      path(`M${x - w * .7} ${y - h * .85} C${x + w * .5} ${y - h * 1.3} ${x + w * 1.2} ${y - h * .4} ${x + w * .92} ${y + h * .55} ` +
           `C${x + w * .45} ${y + h * 1.25} ${x - w * 1.1} ${y + h * 1.1} ${x - w} ${y} C${x - w * .98} ${y - h * .7} ${x - w * .6} ${y - h * 1.02} ${x - w * .3} ${y - h * 1.08}`,
           '#0a8f35', 9, Math.min(1, m.p * 1.4));
      path(`M${r.right - 130} ${y} l30 30 l64 -72`, '#0a8f35', 15, Math.max(0, (m.p - .6) / .4));
    }
  }
}"""

CSS_PEN = """
.head{font-size:58px;padding:8px 0;border-top-width:9px;border-bottom-width:9px}
.qn{margin-top:22px}
.q{font-size:76px;line-height:1.4}
.opts{margin-top:44px}
.opts.grid .opt{font-size:66px;padding:30px 32px}
.pts{margin-top:36px}
.pt{font-size:60px;line-height:1.45;padding:10px 0}
"""

# a very long question is made smaller until the last option is fully on the screen
FIT_JS = """() => {
  const w = document.querySelector('.wrap'), els = [...document.querySelectorAll('.q, .opt, .pt')];
  let n = 0;
  while (w.getBoundingClientRect().bottom > 1050 && n++ < 14)
    for (const e of els) {
      e.style.fontSize = (parseFloat(getComputedStyle(e).fontSize) * .96) + 'px';
      if (e.classList.contains('opt')) { e.style.paddingTop = e.style.paddingBottom = Math.max(14, 30 - n * 3) + 'px'; }
    }
}"""
