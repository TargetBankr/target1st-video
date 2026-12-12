#!/usr/bin/env python3
"""Voice mood test: does Gemini keep its Hindi accent (and not read directions aloud) with a mood?

Voices the same sample lines with every mood mode (plain, tags, structured) and writes mp3 files + a report.
A clip that is much LONGER than its plain version per character is flagged: the instruction was probably read aloud.
Listen to the mp3s too: the accent change is easy to hear, hard to measure.   Output: OUT_DIR (default moodtest/)
"""
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import blocks  # noqa: E402
import build   # noqa: E402

OUT = Path(os.environ.get("OUT_DIR", "moodtest"))
VOICE = os.environ.get("VOICE") or "Kore"
MODEL = os.environ.get("MODEL") or build.GEMINI_MODELS[0]
SLOT = int(os.environ.get("KEY_SLOT") or 1)
MODES = [m.strip() for m in (os.environ.get("MODES") or "plain,tags,structured").split(",") if m.strip()]
MOODS = [m.strip() for m in (os.environ.get("MOODS") or "excited,calm,suspense").split(",") if m.strip()]
LINES = {
    "excited": "आज हम सीखेंगे हरियाणा की नदियाँ, और एग्ज़ाम में यहाँ से हर बार दो सवाल आते हैं।",
    "calm": "GST यानी वस्तु एवं सेवा कर, एक जुलाई दो हज़ार सत्रह से पूरे देश में लागू हुआ।",
    "suspense": "लेकिन ध्यान रहे, यहाँ सबसे ज़्यादा लोग ग़लती करते हैं। क्या आप बता सकते हैं सही जवाब?",
}
DELAY = float(os.environ.get("DELAY") or 21)


def key():
    name = "GEMINI_API_KEY" if SLOT == 1 else f"GEMINI_API_KEY_{SLOT}"
    k = os.environ.get(name)
    if not k:
        sys.exit(f"{name} is not set")
    return k


def dur(p):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                                capture_output=True, text=True).stdout.strip().split(",")[0] or 0)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    k, rows, base = key(), [], {}
    first = True
    for mood in MOODS:
        text = LINES.get(mood) or LINES["calm"]
        for mode in MODES:
            wrap = None if mode == "plain" else blocks.mood_wrap(mood, mode)
            prompt = wrap.replace("{t}", text) if wrap else text
            wav, mp3 = OUT / f"{mood}-{mode}.wav", OUT / f"{mood}-{mode}.mp3"
            if not first:
                time.sleep(DELAY)
            first = False
            try:
                build.gemini_tts_once(prompt, VOICE, MODEL, wav, k, build.gemini_lang_code(text, {}))
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav), "-b:a", "128k", str(mp3)], check=True)
                wav.unlink()
                d = dur(mp3)
            except Exception as e:
                rows.append((mood, mode, None, None, f"FAILED: {str(e)[:120]}"))
                print(f"{mood:9} {mode:11} FAILED {str(e)[:150]}", flush=True)
                continue
            if mode == "plain":
                base[mood] = d
            ratio = d / base[mood] if base.get(mood) else None
            verdict = ""
            if ratio:
                verdict = ("LEAK? much longer, the direction was probably read aloud" if ratio > 1.35 else
                           "short, check it is complete" if ratio < 0.75 else "length ok")
            rows.append((mood, mode, d, ratio, verdict))
            print(f"{mood:9} {mode:11} {d:5.1f}s  x{ratio or 1:.2f}  {verdict}", flush=True)
    rep = ["mood | mode | seconds | vs plain | verdict"] + [
        f"{m} | {mo} | {'' if d is None else f'{d:.1f}'} | {'' if r is None else f'{r:.2f}'} | {v}" for m, mo, d, r, v in rows]
    (OUT / "report.txt").write_text("\n".join(rep), encoding="utf-8")
    print("\n" + "\n".join(rep))
    print("\nNow LISTEN to the mp3s: (1) is the direction spoken? (2) does the accent stay Indian Hindi? (3) is the mood audible?")


main()
