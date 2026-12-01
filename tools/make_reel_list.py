#!/usr/bin/env python3
"""Write site/reels.json: every reel and story release with its caption text, for the manual-posting page (site/index.html).

Used by .github/workflows/reel-list.yml (GitHub Pages). Captions are release assets, which a browser cannot read
directly (no CORS), so this collects them once. Captions already in the previous list are reused (only new releases are
downloaded), so it stays fast.

    python tools/make_reel_list.py [--old https://<user>.github.io/<repo>/reels.json]
"""
import argparse
import concurrent.futures as cf
import json
import os
import re
import subprocess
import urllib.request
from pathlib import Path

REPO = os.environ.get("GITHUB_REPOSITORY", "TargetBankr/target1st-video")
OUT = Path("site/reels.json")


def sh(*cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def natural(s):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)]


def load_list(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return []


def old_captions(url):
    if not url:
        return {}
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return {x["tag"]: x.get("caption", "") for x in json.loads(r.read().decode("utf-8")).get("items", [])}
    except Exception as e:
        print(f"(no previous list: {e})")
        return {}


def caption_of(asset_id):
    return sh("gh", "api", "-H", "Accept: application/octet-stream", f"repos/{REPO}/releases/assets/{asset_id}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", default="")
    a = ap.parse_args()
    out = sh("gh", "api", "--paginate", f"repos/{REPO}/releases?per_page=100", "--jq",
             ".[] | select(.draft | not) | {t: .tag_name, c: .created_at, "
             "a: [.assets[] | {n: .name, id: .id, u: .browser_download_url, s: .size}]}")
    rels = [json.loads(l) for l in out.splitlines() if l.strip()]
    cache = old_captions(a.old)
    ig = set(load_list("ig/posted.json"))
    fb = set(load_list("fb/posted.json"))

    items, todo = [], {}
    for r in rels:
        cap = next((x for x in r["a"] if x["n"].endswith("-caption.txt")), None)
        vid = next((x for x in r["a"] if x["n"].endswith(".mp4")), None)
        if not (cap and vid):
            continue  # YouTube-only build
        t = r["t"]
        base = vid["n"][:-4]                                   # hrgrpd12-r20-story
        story = "-story" in t
        m = re.match(r"(.+?)-r(\d+)(?:-story)?$", base)
        group, part = (m.group(1), int(m.group(2))) if m else (base.replace("-story", ""), 0)
        it = {"tag": t, "group": group, "part": part, "kind": "story" if story else "reel", "created": r["c"],
              "video": vid["u"], "mb": round(vid["s"] / 1e6, 1), "ig": t in ig, "fb": t in fb,
              "caption": cache.get(t, "")}
        if not it["caption"]:
            todo[t] = cap["id"]
        items.append(it)

    print(f"{len(items)} reels/stories, {len(todo)} captions to download")
    with cf.ThreadPoolExecutor(8) as ex:
        res = dict(zip(todo, ex.map(lambda i: _safe(caption_of, i), todo.values())))
    for it in items:
        if it["tag"] in res:
            it["caption"] = res[it["tag"]].strip()

    items.sort(key=lambda x: (x["created"], natural(x["tag"])), reverse=True)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps({"repo": REPO, "extra": (os.environ.get("FB_CAPTION_LINE") or "").strip(), "items": items}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size / 1e3:.0f} KB)")


def _safe(f, x):
    try:
        return f(x)
    except Exception as e:
        print(f"caption download failed for asset {x}: {e}")
        return ""


if __name__ == "__main__":
    main()
