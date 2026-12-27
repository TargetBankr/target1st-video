#!/usr/bin/env python3
"""Post the free questions PDFs to the Telegram channel with your bot.

Takes every "*questions.pdf" found in the releases and sends each file name once (the list is in tg/posted.json).
Needs the repository secret TELEGRAM_BOT_TOKEN, and the bot must be an admin of the channel with "Post messages".
The first big batch is sent silently, so subscribers do not get dozens of notifications.

    python tools/tg_post.py --dry-run
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

CHAT = os.environ.get("TELEGRAM_CHAT") or "@Target1steverywhere"
TOKEN = re.sub(r"\s+", "", os.environ.get("TELEGRAM_BOT_TOKEN") or "")
POSTED = Path("tg/posted.json")
DELAY = timedelta(hours=24)     # a new long video gets a day of views before its answers are on Telegram


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def waiting():
    """{file name: release tag} of PDFs not posted yet, oldest release first."""
    repo = os.environ.get("GITHUB_REPOSITORY") or "{owner}/{repo}"
    out = gh("api", "--paginate", f"repos/{repo}/releases?per_page=100", "--jq",
             ".[] | select(.draft | not) | {t: .tag_name, c: .created_at, a: [.assets[].name]}")
    sent = set(json.loads(POSTED.read_text(encoding="utf-8"))) if POSTED.exists() else set()
    todo = {}
    for r in sorted((json.loads(x) for x in out.splitlines() if x.strip()), key=lambda r: r["c"]):
        for name in r["a"]:
            if not name.endswith("questions.pdf") or name in sent:
                continue
            made = datetime.fromisoformat(r["c"].replace("Z", "+00:00"))
            if r["t"] != "telegram-pdfs" and datetime.now(timezone.utc) - made < DELAY:
                todo.pop(name, None)         # a video built less than a day ago: its PDF waits
            else:
                todo[name] = r["t"]          # the newest copy of a name wins
    return todo, sent


def caption(name):
    """Title of the set from its questions file, else from the file name."""
    stem = name[:-len("-questions.pdf")]
    title = stem
    for f in subprocess.run(["git", "ls-files", "*.json"], capture_output=True, text=True).stdout.split():
        if re.fullmatch(re.escape(stem) + r"(-r0*1)?(\.done[^/]*)?\.json", Path(f).name):
            meta = json.loads(Path(f).read_text(encoding="utf-8")).get("meta", {})
            title = re.sub(r"\s*·?\s*भाग [\d.]+$", "", f'{meta.get("title", stem)} {meta.get("subtitle", "")}'.strip())
            break
    return f"📄 Free PDF: {title[:800]}\n✅ प्रश्न, सही उत्तर और मुख्य पॉइंट्स\n\n{CHAT}"


def send(path, text, silent):
    for _ in range(5):
        try:
            with open(path, "rb") as fh:
                r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendDocument",
                                  data={"chat_id": CHAT, "caption": text, "disable_notification": silent},
                                  files={"document": (path.name, fh, "application/pdf")}, timeout=120)
            res = r.json()
        except Exception as e:   # never print the exception text: it contains the address with the token
            sys.exit(f"Could not reach Telegram ({type(e).__name__}). Run it again later.")
        if res.get("ok"):
            return
        wait = (res.get("parameters") or {}).get("retry_after")
        if not wait:
            sys.exit(f"Telegram refused: {res.get('description')}. Check the token, and that the bot is an admin "
                     f"of {CHAT} with 'Post messages'.")
        time.sleep(wait + 1)
    sys.exit("Telegram keeps asking to slow down. Run it again later.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    todo, sent = waiting()
    print(f"{len(todo)} PDF(s) waiting for {CHAT}")
    if a.dry_run:
        print("\n".join(todo))
        return
    if not TOKEN:
        print("::warning::Secret TELEGRAM_BOT_TOKEN is not set yet, nothing posted")
        return
    silent = len(todo) > 3
    with tempfile.TemporaryDirectory() as tmp:
        for name, tag in todo.items():
            gh("release", "download", tag, "-p", name, "-D", tmp, "--clobber")
            send(Path(tmp, name), caption(name), silent)
            sent.add(name)
            POSTED.parent.mkdir(exist_ok=True)
            POSTED.write_text(json.dumps(sorted(sent), ensure_ascii=False, indent=1), encoding="utf-8")   # after every post
            print(f"posted {name}", flush=True)
            time.sleep(4)


if __name__ == "__main__":
    main()
