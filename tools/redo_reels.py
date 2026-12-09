#!/usr/bin/env python3
"""Redo already-built reels that have more than 5 questions and are NOT posted yet: each becomes two reels (a and b).

    python tools/redo_reels.py --dry-run          # only show what would be redone
    python tools/redo_reels.py --limit 1          # redo the oldest one (a test)
    python tools/redo_reels.py                    # redo all of them

Writes reels/<name>a.done.json and <name>b.done.json and puts the old release into ig/posted.json and fb/posted.json,
so the long reel is never posted. Nothing is deleted: to bring an old reel back, remove its tag from those two files.
Same question text and voice settings as before, so the voice lines come from the cache. Stories are not remade.
"""
import argparse
import json
import re
from pathlib import Path

from ig_publish import all_releases, is_story
from make_reels import HOOKS, MAX_SIZE


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def split(data, name):
    qs, meta = data["questions"], data["meta"]
    half = (len(qs) + 1) // 2
    k = int(m.group(1)) if (m := re.search(r"-r(\d+)$", name)) else 1
    for n, (letter, chunk) in enumerate((("a", qs[:half]), ("b", qs[half:])), 1):
        hook, small = HOOKS[(2 * (k - 1) + n - 1) % len(HOOKS)]
        hook, small = hook.format(n=len(chunk)), small.format(n=len(chunk))
        new = dict(meta, intro=f"{hook} आख़िर तक देखिए और अपना स्कोर कमेंट में बताइए।", intro_show=hook,
                   intro_small=small, reel_of=f"{k}.{n}",
                   title=re.sub(r"(भाग \d+)$", rf"\1.{n}", str(meta.get("title", ""))))
        yield Path("reels", f"{name}{letter}.done.json"), {"meta": new, "questions": chunk}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="how many old reels (0 = all)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--list-file", default="")
    a = ap.parse_args()
    logs = [Path("ig/posted.json"), Path("fb/posted.json")]
    posted = set(load(logs[0]))
    todo = []
    for r in all_releases():
        tag = r["t"]
        if tag in posted or is_story(tag) or not any(x.endswith("-caption.txt") for x in r["a"]):
            continue
        name = re.sub(r"^video-\d+-|\.done.*$", "", tag)
        src = Path("reels", f"{name}.done.json")
        if not src.exists():
            continue
        data = json.loads(src.read_text(encoding="utf-8"))
        if MAX_SIZE < len(data["questions"]) <= 2 * MAX_SIZE + 1:
            todo.append((tag, name, data))
    print(f"{len(todo)} unposted reel(s) have more than {MAX_SIZE} questions")
    if a.limit > 0:
        todo = todo[:a.limit]
    made = []
    for tag, name, data in todo:
        print(f"  {tag} -> {name}a, {name}b")
        for path, new in split(data, name):
            made.append(str(path))
            if not a.dry_run:
                path.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.dry_run:
        print("DRY RUN: nothing changed.")
        return
    for log in logs:
        old = load(log)
        log.parent.mkdir(exist_ok=True)
        log.write_text(json.dumps(old + [t for t, _, _ in todo if t not in old], indent=1), encoding="utf-8")
    if a.list_file:
        Path(a.list_file).write_text("".join(f"{p}\n" for p in made), encoding="utf-8")


if __name__ == "__main__":
    main()
