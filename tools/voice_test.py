#!/usr/bin/env python3
"""Make a short sample with one voice (workflow "Voice test"). It only writes audio files, no repo change.
Choice text looks like "sarvam | ritu_hi_edtech | female"; "compare | sarvam" makes the 4 Sarvam picks together."""
import asyncio
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402  (the same voice calls the videos use)

COMPARE = ["ritu_hi_edtech", "sanchita_hi_edtech", "shruti_hi_edtech", "roopa_hi_narration"]
SPEED = {"sarvam": 1.2, "gemini": 1.3, "edge": 1.75}  # same speeds as the videos
SAMPLE = ("हरियाणा का राज्य पक्षी कौन सा है? ऑप्शन ए, मोर। ऑप्शन बी, काला तीतर। "
          "सही उत्तर है ऑप्शन बी, काला तीतर।")


def pick(choice, custom, engine):
    """-> list of (engine, voice). A typed custom voice wins over the drop-down."""
    parts = [p.strip() for p in choice.split("|")]
    if custom:
        eng = parts[0] if engine == "same as list" else engine
        if eng not in SPEED:
            sys.exit("For a custom voice, choose its engine in the 'engine' box (sarvam, gemini or edge).")
        return [(eng, custom)]
    if parts[0] == "compare":
        return [("sarvam", v) for v in COMPARE]
    return [(parts[0], parts[1])]


def make(engine, voice, text, speed, key, out):
    raw = out.with_suffix(".raw.wav")
    tempo = 1.0
    if engine == "sarvam":
        model = "bulbul:v4-flash" if "_" in voice else "bulbul:v3"  # v4 ids look like name_hi_style
        build.sarvam_tts_once(text, model, voice, speed, raw, key)
    elif engine == "gemini":
        models = sorted(build.GEMINI_MODELS, key=lambda m: not build.style_model(m))
        for i, model in enumerate(models):
            try:
                build.gemini_tts_once(text, voice, model, raw, key, "hi-IN", build.GEMINI_STYLE)
                break
            except Exception as e:
                print(f"  {model} failed: {e}")
                if i == len(models) - 1:
                    raise
        tempo = speed
    else:
        raw = out.with_suffix(".raw.mp3")
        asyncio.run(build.edge_save(text, voice, f"{round((speed - 1) * 100):+d}%", "+0Hz", raw))
    af = ["-filter:a", f"atempo={tempo}"] if tempo != 1.0 else []
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), *af, "-b:a", "128k", str(out)], check=True)
    raw.unlink()


def main():
    env = os.environ
    if not shutil.which("ffmpeg"):  # check first, so no voice credits are spent for nothing
        sys.exit("ffmpeg is not installed on this runner.")
    voices = pick(env.get("CHOICE", ""), env.get("CUSTOM_VOICE", "").strip(), env.get("ENGINE", "same as list"))
    text = env.get("TEXT", "").strip() or SAMPLE
    if len(text) > 500:
        sys.exit("Keep the sample text under 500 characters (it is only a test and costs credits).")
    slot = env.get("KEY_SLOT", "1")
    out_dir = Path(env.get("OUT_DIR") or tempfile.mkdtemp())
    out_dir.mkdir(parents=True, exist_ok=True)
    failed = 0
    for engine, voice in voices:
        key = ""
        if engine != "edge":
            name = engine.upper() + "_API_KEY" + ("" if slot == "1" else f"_{slot}")
            key = env.get(name, "")
            if not key:
                sys.exit(f"{name} is not set in the repository secrets.")
        speed = float(env.get("SPEED", "").strip() or SPEED[engine])
        out = out_dir / (re.sub(r"[^A-Za-z0-9_-]", "-", f"{engine}_{voice}") + ".mp3")
        try:
            make(engine, voice, text, speed, key, out)
            print(f"OK: {out.name}")
        except Exception as e:
            detail = e.read().decode("utf-8", "replace")[:300] if hasattr(e, "read") else ""
            print(f"::error::{engine} {voice} failed: {e} {detail}")
            failed += 1
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
