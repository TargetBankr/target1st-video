#!/usr/bin/env python3
"""Show which Gemini voice keys/models are out of today's quota (workflow "Gemini quota check").
It only reads the quota memory the video builds save (_quota_dead.json). No Gemini call, nothing changed."""
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402  (same model list the videos use)

QUOTA_FILE = Path("output/work/audio/_quota_dead.json")
PT, IST = ZoneInfo("America/Los_Angeles"), ZoneInfo("Asia/Kolkata")


def main():
    now = datetime.now(PT)
    today = now.strftime("%Y-%m-%d")
    reset = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), PT).astimezone(IST)
    dead = set()
    try:
        data = json.loads(QUOTA_FILE.read_text(encoding="utf-8"))
        if data.get("day") == today:  # an older day means the quota has reset since then
            dead = {(int(s), m) for s, m in data.get("dead", [])}
    except (OSError, ValueError):
        pass

    slots = [n for n in range(1, 6) if os.environ.get(f"HAS_KEY_{n}") == "true"]
    models = list(build.GEMINI_MODELS) + sorted({m for _, m in dead} - set(build.GEMINI_MODELS))
    left = sum((s, m) not in dead for s in slots for m in models)

    lines = ["## Gemini voice quota",
             f"**{left} of {len(slots) * len(models)}** key + model pairs not used up · "
             f"resets **{reset:%d %b, %I:%M %p} IST**", "",
             "| Key | " + " | ".join(m.replace("gemini-", "") for m in models) + " |",
             "|---" * (len(models) + 1) + "|"]
    for s in slots:
        name = "GEMINI_API_KEY" + ("" if s == 1 else f"_{s}")
        lines.append(f"| {name} | " + " | ".join("❌ out" if (s, m) in dead else "✅" for m in models) + " |")
    if not slots:
        lines = ["## Gemini voice quota", "No GEMINI_API_KEY secret found."]
    lines += ["", "✅ means no build has hit the daily limit on it today. Google does not tell how many requests are left."]

    text = "\n".join(lines) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text)


if __name__ == "__main__":
    main()
