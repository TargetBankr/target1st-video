#!/usr/bin/env python3
"""Post clock: starts the posting workflows ON TIME, without relying on GitHub's own "schedule".

Why: GitHub's cron is best effort. "every hour" really fired only about 3 times a day at random hours
(and on 1 Dec only once), so reels and stories went out late or not at all.

How: workflow "3 · Post clock" runs this script. It
  1. starts "3 · Post to Instagram" (and Facebook if FB_SCHEDULED_POSTING=true) once right away (makes up missed slots),
  2. sleeps until the next reel/story slot (tools/due_kinds.py SLOTS) and starts them again, slot after slot,
  3. after about 5.5 hours (GitHub's job limit is 6 h) starts a fresh copy of itself, so the clock never stops.
The posting workflows still ask tools/due_kinds.py, so an extra start never double-posts.
Public repo = Actions minutes are free.

    python tools/post_clock.py --run-id 123 [--parent 122] [--dry]
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from due_kinds import IST, SLOTS  # noqa: E402

REF = os.environ.get("GITHUB_REF_NAME", "main")
REPO = os.environ.get("GITHUB_REPOSITORY", "")
LIFETIME = 5 * 3600 + 30 * 60      # then hand over to a fresh run
AFTER_SLOT = 60                    # start 1 minute after the slot time


def log(msg):
    print(f"[{dt.datetime.now(IST):%d %b %H:%M:%S} IST] {msg}", flush=True)


def gh(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if r.returncode != 0:
        log(f"gh {' '.join(args)} failed: {r.stderr.strip()}")
    return r


def other_clocks(run_id, parent):
    """Active post-clock runs other than me and my parent."""
    ids = []
    for status in ("in_progress", "queued"):
        r = gh("api", f"repos/{REPO}/actions/workflows/post-clock.yml/runs?status={status}&per_page=20")
        if r.returncode == 0:
            ids += [x["id"] for x in json.loads(r.stdout).get("workflow_runs", [])]
    return sorted(i for i in set(ids) if i not in (run_id, parent))


def fire(dry):
    targets = ["post-reel.yml"]
    if os.environ.get("FB_ON") == "true":
        targets.append("post-facebook.yml")
    for wf in targets:
        if dry:
            log(f"(dry) would start {wf}")
            continue
        r = gh("workflow", "run", wf, "--ref", REF, "-f", "auto=true")
        log(f"started {wf}" if r.returncode == 0 else f"could NOT start {wf}")


def next_slot(now):
    cands = []
    for d in range(0, 2):
        day = now.date() + dt.timedelta(days=d)
        for kind in SLOTS:
            for h, m in SLOTS[kind]:
                s = dt.datetime(day.year, day.month, day.day, h, m, tzinfo=IST) + dt.timedelta(seconds=AFTER_SLOT)
                if s > now:
                    cands.append(s)
    return min(cands)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", type=int, required=True)
    ap.add_argument("--parent", type=int, default=0)
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()

    others = other_clocks(a.run_id, a.parent)
    if any(i < a.run_id for i in others):
        log(f"another clock is already running ({others}); this one stops.")
        return
    start = time.time()

    fire(a.dry)                                   # make up anything missed
    deadline = start + LIFETIME
    while True:
        now = dt.datetime.now(IST)
        nxt = next_slot(now)
        if nxt.timestamp() > deadline:
            # The next slot is further away than this clock may live (overnight gap 21:00 -> 08:00 is 11 h).
            # Sleep until the deadline, THEN hand over. Breaking out at once made every clock hand over to a new one
            # within seconds: ~100 clock + ~100 "Post to Instagram" runs in 20 minutes on 1 Dec.
            log(f"next slot {nxt:%a %H:%M} IST is beyond this clock's lifetime; sleeping until the hand-over")
            while time.time() < deadline:
                time.sleep(min(300, max(1, deadline - time.time())))
            break
        log(f"sleeping until {nxt:%a %H:%M} IST")
        while time.time() < nxt.timestamp():
            time.sleep(min(300, max(1, nxt.timestamp() - time.time())))
        fire(a.dry)

    if a.dry:
        log("(dry) would start the next clock")
        return
    if time.time() - start < 600:
        # safety net: a clock that lived under 10 minutes must never start another one (no runaway chains)
        log("this clock ran for under 10 minutes; NOT handing over (the backup schedule restarts the clock)")
        return
    r = gh("workflow", "run", "post-clock.yml", "--ref", REF, "-f", f"parent={a.run_id}")
    log("handed over to a fresh clock" if r.returncode == 0 else "could NOT start the next clock (the backup schedule restarts it)")


if __name__ == "__main__":
    main()
