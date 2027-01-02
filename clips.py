"""Own video clips (start / middle / end) joined into a long video.

The web page (site/index.html, "Clips" tab) writes clips/<name>.clips.json:
    {"start": {"id": "<Drive file id>", "name": "a.mp4"}, "end": {...}, "mid": [{"after": 10, "id": "...", "name": "..."}]}
The clips live in Google Drive, never in the repo. build.py calls load() and fetch() BEFORE any voice is made (a bad
link costs nothing), and join() after the question video is ready.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

W, H, FPS = 1920, 1080, 30


def name_of(json_path):
    return re.sub(r"\.done.*$", "", Path(json_path).stem)


def load(json_path):
    p = Path("clips") / f"{name_of(json_path)}.clips.json"
    if not p.exists():
        return None
    spec = json.loads(p.read_text(encoding="utf-8"))
    return spec if (spec.get("start") or spec.get("end") or spec.get("mid")) else None


def _run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"Command failed: {' '.join(map(str, cmd))[:300]}\n{r.stderr[-1500:]}")
    return r.stdout


def _info(path):
    out = _run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration", "-of", "json", str(path)])
    d = json.loads(out)
    kinds = [s.get("codec_type") for s in d.get("streams", [])]
    return float(d.get("format", {}).get("duration", 0) or 0), "video" in kinds, "audio" in kinds


def _get(clip, dest):
    if clip.get("path"):   # a local file (used for testing)
        return Path(clip["path"])
    import gdown
    try:
        got = gdown.download(id=clip["id"], output=str(dest), quiet=True)
    except Exception as e:
        got, why = None, str(e)[:300]
    else:
        why = "no file came back"
    if not got:
        sys.exit(f"Could not download your clip '{clip.get('name', clip.get('id'))}' from Google Drive: {why}\n"
                 "Check that it is still in the 'Target1st Clips' folder and fully uploaded, press Refresh on the "
                 "Clips tab (it turns link sharing on), then build again. No voice was made, nothing was spent.")
    return Path(got)


def _normalise(src, dst):
    """Any phone video -> 1920x1080, 30 fps, same sound format as the question video."""
    dur, has_v, has_a = _info(src)
    if not has_v or dur <= 0:
        sys.exit(f"'{src.name}' is not a playable video.")
    cmd = ["ffmpeg", "-y", "-i", str(src)]
    if not has_a:
        cmd += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,"
          f"setsar=1,fps={FPS},format=yuv420p")
    cmd += ["-map", "0:v:0", "-map", "0:a:0" if has_a else "1:a:0", "-vf", vf]
    if has_a:
        cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-c:a", "aac", "-b:a", "160k",
            "-ar", "48000", "-ac", "2", str(dst)]
    _run(cmd)
    return _info(dst)[0]


def fetch(spec, work, n_questions, limited=False):
    """Download and prepare every clip. Returns {"start": clip|None, "end": clip|None, "mid": [clip, ...]}."""
    d = Path(work) / "clips"
    d.mkdir(parents=True, exist_ok=True)
    mids = sorted(spec.get("mid") or [], key=lambda c: int(c["after"]))
    for c in mids:
        n = int(c["after"])
        if n < 1 or (n > n_questions and not limited):
            sys.exit(f"Clip '{c.get('name')}' is set after question {n}, but this video has {n_questions} questions.")
        c["after"] = min(n, n_questions)

    def one(c, tag):
        if not c:
            return None
        print(f"Clip ({tag}): {c.get('name', '')}", flush=True)
        src = _get(c, d / f"{tag}.src")
        out = d / f"{tag}.mp4"
        dur = _normalise(src, out)
        if not c.get("path"):
            src.unlink(missing_ok=True)
        print(f"  ready, {dur:.1f} s", flush=True)
        return dict(c, file=out, dur=dur)

    return {"start": one(spec.get("start"), "start"), "end": one(spec.get("end"), "end"),
            "mid": [one(c, f"mid{k}") for k, c in enumerate(mids, 1)]}


def strip_steps(steps, clips):
    """Your start clip replaces the spoken hook/intro, your end clip replaces the spoken outro."""
    drop = set()
    if clips.get("start"):
        drop |= {"hook", "intro"}
    if clips.get("end"):
        drop.add("outro")
    return [s for s in steps if s["state"]["mode"] not in drop]


def cut_point(steps, after, total):
    """Time in the question video where a clip 'after question N' goes in."""
    for s in steps:
        if s["state"]["mode"] == "q" and s["state"].get("i") == after + 1:
            return s["t"]
    for s in steps:   # after the last question: before the Telegram slide / outro
        if s["state"]["mode"] in ("tgcta", "outro") and any(
                p["state"].get("i") == after and p["t"] < s["t"] for p in steps):
            return s["t"]
    return total


def join(mp4, clips, steps, chapters, total):
    """Rewrite mp4 with the clips in place. Returns (new chapters, new total length)."""
    cuts = [(round(cut_point(steps, c["after"], total) * FPS) / FPS, c) for c in clips["mid"]]
    parts, prev = [], 0.0          # ("main", from, to) or ("clip", clip)
    if clips["start"]:
        parts.append(("clip", clips["start"]))
    for at, c in cuts:
        if at - prev > 0.01:
            parts.append(("main", prev, at))
            prev = at
        parts.append(("clip", c))
    if total - prev > 0.01:
        parts.append(("main", prev, None))
    if clips["end"]:
        parts.append(("clip", clips["end"]))

    mp4 = Path(mp4)
    main = mp4.with_name("questions-only.mp4")
    mp4.replace(main)
    inputs, graph, labels = [], [], ""
    for k, p in enumerate(parts):   # each part is its own input: seeking is fast and memory stays flat
        if p[0] == "clip":
            inputs += ["-i", str(p[1]["file"])]
        else:
            inputs += ["-ss", f"{p[1]:.4f}"] + ([] if p[2] is None else ["-t", f"{p[2] - p[1]:.4f}"]) + ["-i", str(main)]
        graph.append(f"[{k}:v]fps={FPS},format=yuv420p,setsar=1,setpts=PTS-STARTPTS[v{k}];"
                     f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a{k}]")
        labels += f"[v{k}][a{k}]"
    graph.append(f"{labels}concat=n={len(parts)}:v=1:a=1[v][a]")
    _run(["ffmpeg", "-y"] + inputs + ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]",
          "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-c:a", "aac", "-b:a", "160k",
          "-movflags", "+faststart", str(mp4)])
    main.unlink()

    first = clips["start"]["dur"] if clips["start"] else 0.0
    out = [(0.0, "Intro")] if clips["start"] else []
    for t, name in chapters:
        shift = first + sum(c["dur"] for at, c in cuts if t >= at - 0.02)
        out.append((t + shift, name))
    length = total + first + sum(c["dur"] for _, c in cuts) + (clips["end"]["dur"] if clips["end"] else 0.0)
    if clips["end"]:
        out.append((length - clips["end"]["dur"], "Outro"))
    print(f"Your clips are joined: {len(parts)} parts, {length / 60:.1f} min", flush=True)
    return out, length
