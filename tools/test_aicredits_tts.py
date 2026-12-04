#!/usr/bin/env python3
"""Small test: can the AICredits key voice one Hindi line with Gemini TTS? Not used by the video pipeline."""
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import wave

URL = "https://api.aicredits.in/v1/audio/speech"
MODELS = ["google/gemini-3.8-flash-tts", "google/gemini-3.8-flash-lite-tts"]
TEXT = "नमस्ते दोस्तों! पहला प्रश्न: हरियाणा राज्य का गठन कब हुआ था? सही उत्तर है, एक नवंबर उन्नीस सौ छियासठ।"
OUT = "tts_test"
SPEED = 1.15                                # same as the Mega Revision videos


def save(data, kind, name):
    """Write the reply as a playable file. Returns the path, or None when it is not audio."""
    if data[:4] == b"RIFF":
        path = name + ".wav"
    elif data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0 and "mpeg" in kind):
        path = name + ".mp3"
    elif "json" in kind or "text" in kind or data[:1] in (b"{", b"<") or len(data) < 2000:
        return None
    else:                                   # raw samples (Gemini's own format): 24 kHz, 16 bit, mono
        path = name + ".wav"
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(data[: len(data) // 2 * 2])
        return path
    with open(path, "wb") as f:
        f.write(data)
    return path


def speed_up(path):
    """A second copy at video speed (ffmpeg atempo, as build.py does). The original is kept if this fails."""
    fast = f"{os.path.splitext(path)[0]}-{SPEED}x.wav"
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", path, "-filter:a", f"atempo={SPEED:.3f}", fast], check=True)
        print(f"   {SPEED}x copy -> {fast}")
    except Exception as e:
        print(f"   could not make the {SPEED}x copy: {e}")


def main():
    key = os.environ.get("AICREDITS_API_KEY", "").strip()
    if not key:
        print("::error::secret AICREDITS_API_KEY is missing")
        return 2
    os.makedirs(OUT, exist_ok=True)
    worked = 0
    for model in MODELS:
        for fmt in ("pcm", "mp3"):          # the second format is tried only if the first is refused
            body = {"model": model, "input": TEXT, "voice": "Kore", "response_format": fmt}
            req = urllib.request.Request(URL, data=json.dumps(body).encode("utf-8"), headers={
                "Content-Type": "application/json", "Authorization": f"Bearer {key}"})
            try:
                with urllib.request.urlopen(req, timeout=180) as r:
                    data, kind = r.read(), r.headers.get("Content-Type", "")
            except urllib.error.HTTPError as e:
                print(f"{model} ({fmt}): HTTP {e.code} {e.read().decode('utf-8', 'ignore')[:600]}")
                if e.code in (400, 415, 422):
                    continue
                break
            except Exception as e:
                print(f"{model} ({fmt}): {type(e).__name__}: {e}")
                break
            path = save(data, kind, os.path.join(OUT, model.split("/")[-1]))
            if path:
                print(f"OK {model} ({fmt}): {len(data)} bytes, type '{kind}' -> {path}")
                worked += 1
                speed_up(path)
            else:
                print(f"{model} ({fmt}): reply is not audio, type '{kind}': {data[:600]!r}")
            break                           # a 200 reply is billed: never ask the same model twice
    print(f"{worked} of {len(MODELS)} models made audio. Check the charge on the AICredits dashboard.")
    return 0 if worked else 1


if __name__ == "__main__":
    sys.exit(main())
