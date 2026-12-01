#!/usr/bin/env python3
"""Post one finished reel or story (a GitHub release made by video.yml) to the Target1st FACEBOOK PAGE.

Used by .github/workflows/post-facebook.yml. Needs the repository secrets FB_PAGE_TOKEN and FB_PAGE_ID.
Never prints the token. Separate from Instagram on purpose: its own posted list (fb/posted.json), its own
workflow and its own pause switch, so a Facebook problem can never stop Instagram posting (and the reverse).

    python tools/fb_publish.py --dry-run               # check token + page, pick the release, post nothing
    python tools/fb_publish.py                         # post the oldest reel not posted to Facebook yet
    python tools/fb_publish.py --kind story            # oldest story not posted to Facebook yet
    python tools/fb_publish.py --tag video-12-xxx      # post this release

Token: FB_PAGE_TOKEN should be a PAGE access token. A long-lived Page token (made from a long-lived user token)
does not expire, so no refresh workflow is needed. If you paste a USER token instead, this script finds the Page
token for FB_PAGE_ID by itself (via /me/accounts), as long as the user token has pages_show_list.

Upload: the video is downloaded from the release in the runner and sent to Facebook as bytes (no public-link fetch
needed). Reels -> /{page}/video_reels, stories -> /{page}/video_stories (3-step start / upload / finish).

Optional repository VARIABLE FB_CAPTION_LINE: one extra line added at the end of every Facebook reel caption
(Facebook allows links in captions, e.g. the notes and mocks links). Instagram captions are not touched.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ig_publish import all_releases, is_story  # noqa: E402  (pure helpers, no Instagram calls)

VERSION = (os.environ.get("FB_API_VERSION", "").strip().strip("/") or "v22.0")
GRAPH = f"https://graph.facebook.com/{VERSION}"
POSTED = Path("fb/posted.json")
RAW_TOKEN = os.environ.get("FB_PAGE_TOKEN") or ""
PAGE_ID = re.sub(r"\D", "", os.environ.get("FB_PAGE_ID") or "")
CAPTION_LINE = (os.environ.get("FB_CAPTION_LINE") or "").strip()


def clean_token(t):
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"^(?:access_token=|Bearer|OAuth)", "", t, flags=re.I)
    return t.strip("\"'`<>.,;")


TOKEN = clean_token(RAW_TOKEN)
_secrets = [TOKEN]  # every token string we hold, hidden from all output


def hide(s):
    for t in _secrets:
        if t:
            s = s.replace(t, "***")
    return s


def die(msg):
    print(f"ERROR: {hide(str(msg))}")
    sys.exit(1)


def api(method, path, params=None, token=None):
    url = f"{GRAPH}/{path}"
    params = dict(params or {})
    params["access_token"] = token or TOKEN
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            err = json.loads(body).get("error", {})
            body = f"{err.get('message')} (code {err.get('code')}, subcode {err.get('error_subcode')})"
        except Exception:
            pass
        hint = ""
        if "code 190" in body:
            hint = "\nThe token is invalid or expired: make a new Page token and paste it into the secret FB_PAGE_TOKEN."
        elif "code 200" in body or "code 10)" in body or "permission" in body.lower():
            hint = ("\nPermission missing: the token needs pages_show_list, pages_read_engagement and pages_manage_posts, "
                    "and you must be an admin of the Page.")
        die(f"Facebook API {method} /{path} failed: HTTP {e.code}: {body}{hint}")
    except Exception as e:
        die(f"Facebook API {method} /{path} failed: {e}")


def page_token():
    """Return a Page token for PAGE_ID (the secret itself if it already is one)."""
    if not TOKEN:
        die("secret FB_PAGE_TOKEN is empty. Add it in GitHub: Settings > Secrets and variables > Actions.")
    if not PAGE_ID:
        die("secret FB_PAGE_ID is empty. It is the number in Page > About > Page transparency (or Meta Business Suite > Settings).")
    me = api("GET", "me", {"fields": "id,name"})
    if str(me.get("id")) == PAGE_ID:
        print(f"Token works: Facebook Page '{me.get('name')}' (id {PAGE_ID})")
        return TOKEN
    # a user token: look up the page's own token
    print(f"The secret is a USER token ({me.get('name')}); looking up the Page token for {PAGE_ID}...")
    acc = api("GET", "me/accounts", {"fields": "id,name,access_token", "limit": 100})
    for p in acc.get("data", []):
        if str(p.get("id")) == PAGE_ID and p.get("access_token"):
            _secrets.append(p["access_token"])
            print(f"Found Page '{p.get('name')}' (id {PAGE_ID})")
            return p["access_token"]
    names = ", ".join(f"{p.get('name')} ({p.get('id')})" for p in acc.get("data", [])) or "none"
    die(f"Page {PAGE_ID} is not among the pages this token manages: {names}")


def sh(*cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def load_posted():
    try:
        return json.loads(POSTED.read_text(encoding="utf-8"))
    except Exception:
        return []


def pick_release(tag, kind):
    if tag:
        try:
            assets = [a["name"] for a in json.loads(sh("gh", "release", "view", tag, "--json", "assets"))["assets"]]
        except subprocess.CalledProcessError:
            die(f"release {tag} not found")
        rels = [{"t": tag, "a": assets}]
    else:
        rels = all_releases()
    posted = set(load_posted())
    for r in rels:
        t, assets = r["t"], r["a"]
        if not tag and (t in posted or is_story(t) != (kind == "story")):
            continue
        cap = next((a for a in assets if a.endswith("-caption.txt")), None)
        vid = next((a for a in assets if a.endswith(".mp4")), None)
        if cap and vid:
            return t, vid, cap
        if tag:
            die(f"release {t} has no reel caption (-caption.txt) - it was not built with aspect=reel")
    die(f"no {kind} left that is not on Facebook yet")


def upload_bytes(upload_url, path, token):
    data = path.read_bytes()
    req = urllib.request.Request(upload_url, data=data, method="POST", headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(data)),
        "Content-Type": "application/octet-stream"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            res = json.loads(r.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        die(f"video upload failed: HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}")
    if not res.get("success"):
        die(f"video upload did not report success: {res}")
    print(f"Uploaded {len(data) / 1e6:.1f} MB")


def wait_ready(video_id, token, story):
    """Poll the video until Facebook has processed (and for reels, published) it."""
    for i in range(48):  # up to ~12 minutes
        time.sleep(15)
        s = api("GET", video_id, {"fields": "status"}, token).get("status", {})
        vs = s.get("video_status", "")
        proc = (s.get("processing_phase") or {}).get("status", "")
        pub = (s.get("publishing_phase") or {}).get("status", "")
        print(f"  [{(i + 1) * 15:>3}s] video {vs}, processing {proc}, publishing {pub}")
        if vs == "error" or proc == "error" or pub == "error":
            die(f"Facebook could not process the video: {json.dumps(s)[:600]}")
        if story and vs == "ready":
            return
        if not story and (pub == "complete" or vs == "published"):
            return
        if not story and vs == "ready" and proc == "complete" and pub in ("", "not_started", "complete"):
            if i >= 3:
                return
    print("WARNING: Facebook is still processing after 12 minutes. It was submitted and will usually appear by itself.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--kind", default="reel", choices=["reel", "story"])
    ap.add_argument("--if-empty-ok", action="store_true", help="nothing to post is not an error (scheduled runs)")
    a = ap.parse_args()

    token = page_token()
    try:
        tag, vid, cap = pick_release(a.tag.strip(), a.kind)
    except SystemExit:
        if a.if_empty_ok and not a.tag.strip():
            print("Nothing to post right now.")
            return
        raise
    story = is_story(tag)
    print(f"Release: {tag}\nVideo: {vid}\nPosting as a Facebook {'STORY' if story else 'REEL'}")
    work = Path("fbreel")
    work.mkdir(exist_ok=True)
    sh("gh", "release", "download", tag, "--pattern", cap, "--dir", str(work), "--clobber")
    caption = Path(work, cap).read_text(encoding="utf-8").strip()
    if CAPTION_LINE and not story:
        caption = caption + "\n\n" + CAPTION_LINE
    if not story:
        print("---- caption ----\n" + caption + "\n-----------------")
    if a.dry_run:
        print("DRY RUN OK: token and Page work, release found. Nothing was posted.")
        return

    sh("gh", "release", "download", tag, "--pattern", vid, "--dir", str(work), "--clobber")
    edge = "video_stories" if story else "video_reels"
    start = api("POST", f"{PAGE_ID}/{edge}", {"upload_phase": "start"}, token)
    video_id, upload_url = start.get("video_id"), start.get("upload_url")
    if not video_id or not upload_url:
        die(f"Facebook did not start the upload: {start}")
    print(f"Upload started, video id {video_id}")
    upload_bytes(upload_url, Path(work, vid), token)

    if story:
        wait_ready(video_id, token, story=True)
        fin = api("POST", f"{PAGE_ID}/{edge}", {"upload_phase": "finish", "video_id": video_id}, token)
    else:
        fin = api("POST", f"{PAGE_ID}/{edge}", {"upload_phase": "finish", "video_id": video_id,
                                               "video_state": "PUBLISHED", "description": caption}, token)
    if not fin.get("success", True) and not fin.get("post_id"):
        die(f"Facebook did not accept the finish step: {fin}")
    if not story:
        wait_ready(video_id, token, story=False)
    link = f"https://www.facebook.com/{fin['post_id']}" if fin.get("post_id") else f"https://www.facebook.com/reel/{video_id}"
    print(f"PUBLISHED {'story' if story else 'reel'} on Facebook: {link}")

    POSTED.parent.mkdir(exist_ok=True)
    posted = load_posted()
    posted.append(tag)
    POSTED.write_text(json.dumps(posted, indent=1), encoding="utf-8")
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"Posted **{tag}** to Facebook ({'story' if story else 'reel'}): {link}\n")


if __name__ == "__main__":
    main()
