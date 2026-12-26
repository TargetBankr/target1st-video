#!/usr/bin/env python3
"""Add the Telegram ending to reels/stories that are already built but not posted yet. No Gemini / Sarvam tokens:
the old video is kept, a short card with the QR is joined to it (voice: free Edge voice), and the release's video and
caption are replaced. A caption that already has the Telegram link is skipped, so it is safe to run again and again.
A story that has no room (60 s at most) gets the card over its last seconds instead.

    python tools/tg_stamp.py --dry-run
    python tools/tg_stamp.py --limit 60
    python tools/tg_stamp.py --pdfs        # also: one free questions PDF per set, in the release "telegram-pdfs"
"""
import argparse
import asyncio
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
from ig_publish import all_releases, is_story  # noqa: E402

META = {"title": "Target1st", "channel": "Target1st"}


def sh(*cmd):
    for n in range(3):
        r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
        if r.returncode == 0:
            return r.stdout
        if n < 2:
            subprocess.run(["sleep", str(20 * (n + 1))])
    raise RuntimeError(f"{' '.join(str(c) for c in cmd[:4])}: {r.stderr[-500:]}")


def posted(path):
    try:
        return set(json.loads(Path(path).read_text(encoding="utf-8")))
    except FileNotFoundError:
        return set()


def make_card(d):
    """Picture and voice of the ending."""
    from playwright.sync_api import sync_playwright
    png, mp3 = d / "card.png", d / "card.mp3"
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel="chrome")
        except Exception:
            browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1920})
        page.set_content(build.page_html(META, [], {"mode": "tgcta"}, "royal", "list", "quiz", "reel"))
        page.evaluate("document.fonts.ready")
        page.screenshot(path=str(png))
        browser.close()
    say = build.tg_step(META, "reel")["say"]
    for n, (voice, rate) in enumerate((("hi-IN-MadhurNeural", "+35%"), ("hi-IN-MadhurNeural", "+0%"),
                                       ("hi-IN-SwaraNeural", "+0%"), ("hi-IN-SwaraNeural", "+0%"))):
        try:
            asyncio.run(build.edge_save(say, voice, rate, "+0Hz", mp3))
            if mp3.stat().st_size > 0:
                return png, mp3, max(4.0, build.probe(mp3) + 0.4)
        except Exception as e:
            print(f"Edge voice try {n + 1} failed: {str(e)[:120]}", flush=True)
            time.sleep(10)
    # never stop for the voice: a silent 4 s card still shows the QR and the words
    print("::warning::No free Edge voice right now, the card is added without a voice")
    build.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", "4", mp3])
    return png, mp3, 4.0


def stamp(src, out, png, mp3, secs, story):
    length = build.probe(src)
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
           "-movflags", "+faststart", out]
    if story and length + secs > 59.5:   # no room: show the card over the last seconds, sound unchanged
        fc = f"[0:v][1:v]overlay=enable='gte(t,{max(0, length - 5):.2f})'[v]"
        build.run(["ffmpeg", "-y", "-i", src, "-i", png, "-filter_complex", fc, "-map", "[v]", "-map", "0:a"] + enc)
        return
    v = f"scale=1080:1920,setsar=1,fps={build.FPS},format=yuv420p"
    a = "aresample=48000,aformat=channel_layouts=mono"
    fc = (f"[0:v]{v}[v0];[1:v]{v}[v1];[0:a]{a}[a0];[2:a]{a},apad=whole_dur={secs:.3f}[a1];"
          "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
    build.run(["ffmpeg", "-y", "-i", src, "-loop", "1", "-t", f"{secs:.3f}", "-i", png, "-i", mp3,
               "-filter_complex", fc, "-map", "[v]", "-map", "[a]"] + enc)


def new_caption(text):
    line = f"📲 Free PDF के लिए Telegram: {build.TG_URL}"
    if "📲 Telegram: @Target1stsupport" in text:
        return text.replace("📲 Telegram: @Target1stsupport", line)
    return text.rstrip() + "\n" + line


def pdfs(tags, d):
    """One PDF of all questions for every set that has a reel waiting."""
    groups = sorted({re.sub(r"^video-\d+-|-story$|-r\d+[ab]?(-story)?$|\.done.*$", "", t) for t in tags})
    files = sh("git", "ls-files", "*.json").split()
    made = []
    for g in groups:
        full = [f for f in files if not f.startswith("reels/") and re.fullmatch(re.escape(g) + r"(\.done[^/]*)?\.json", Path(f).name)]
        parts = full[:1] or sorted(f for f in files if re.fullmatch(r"reels/" + re.escape(g) + r"-r\d+[ab]?\.done\.json", f))
        if not parts:
            print(f"  no questions file for set {g}, no PDF")
            continue
        datas = [json.loads(Path(f).read_text(encoding="utf-8")) for f in parts]
        qs = [build.norm_question(q) for x in datas for q in x["questions"]]
        meta = dict(datas[0]["meta"], telegram=True)
        meta["title"] = re.sub(r"\s*·?\s*भाग [\d.]+$", "", meta.get("title", g))
        out = d / f"{g}-questions.pdf"
        build.write_pdf(meta, qs, out)
        made.append(out)
    if not made:
        return
    try:
        sh("gh", "release", "view", "telegram-pdfs", "--json", "tagName")
    except RuntimeError:
        sh("gh", "release", "create", "telegram-pdfs", "--title", "Free PDFs for Telegram",
           "--notes", "Post these on the Telegram channel: the reel endings promise them.")
    sh("gh", "release", "upload", "telegram-pdfs", *made, "--clobber")
    print(f"{len(made)} PDF(s) in the release telegram-pdfs")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pdfs", action="store_true")
    a = ap.parse_args()
    ig, fb = posted("ig/posted.json"), posted("fb/posted.json")
    rels = [r for r in all_releases() if any(x.endswith("-caption.txt") for x in r["a"])]
    rels = [r for r in rels if r["t"] not in ig or r["t"] not in fb]
    rels.sort(key=lambda r: r["t"] in ig)        # waiting for Instagram first (keeps oldest-first inside each part)
    print(f"{len(rels)} reels/stories not posted everywhere")
    if a.dry_run:
        return
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        if a.pdfs:
            pdfs([r["t"] for r in rels], d)
        card = make_card(d)
        done = 0
        for r in rels:
            if a.limit and done >= a.limit:
                break
            tag = r["t"]
            mp4 = next((x for x in r["a"] if x.endswith(".mp4")), None)
            cap = next(x for x in r["a"] if x.endswith("-caption.txt"))
            if not mp4:
                continue
            w = d / "w"
            subprocess.run(["rm", "-rf", str(w)])
            w.mkdir()
            try:
                sh("gh", "release", "download", tag, "-p", cap, "-D", w)
                text = (w / cap).read_text(encoding="utf-8")
                if build.TG_URL in text:
                    continue
                sh("gh", "release", "download", tag, "-p", mp4, "-D", w)
                (w / "new").mkdir()
                stamp(w / mp4, w / "new" / mp4, *card, is_story(tag))
                sh("gh", "release", "upload", tag, w / "new" / mp4, "--clobber")
                (w / cap).write_text(new_caption(text), encoding="utf-8")
                sh("gh", "release", "upload", tag, w / cap, "--clobber")   # last: marks the reel as done
                done += 1
                print(f"{done}. {tag}", flush=True)
            except (Exception, SystemExit) as e:
                print(f"::warning::{tag}: {str(e)[:300]}", flush=True)
                if "rate limit" in str(e).lower():
                    break
        print(f"Added the Telegram ending to {done} video(s)")


if __name__ == "__main__":
    main()
