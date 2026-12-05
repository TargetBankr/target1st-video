#!/usr/bin/env python3
"""Add questions written in the Gemini app to the mega revision bank. No API calls.

Reads series/PASTE_HERE.txt (one or more pasted Gemini replies), checks each question with the same rules as the
automatic maker, drops repeats, adds the rest to series/mega/pool.jsonl and empties the file for the next paste.
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_mega import (DIR, LANGUAGE, SUBJECTS, jload, jsave, known_pairs, pick_topics, read_bank, save_pool,  # noqa: E402
                       split_of, stock, subject_key)
from make_series import answer_key, clean, is_duplicate, toks  # noqa: E402

PASTE = "series/PASTE_HERE.txt"
CITE = re.compile(r"\s*\[(?:cite(?:_start|_end)?[^\]]*|\d+(?:\s*,\s*\d+)*)\]")


def blocks(text):
    """One entry per pasted reply. Questions are read one by one, so a broken or cut-off question loses only itself."""
    text = CITE.sub("", text)
    dec = json.JSONDecoder(strict=False)             # a line break inside a sentence is fine
    starts = [m.start() for m in re.finditer(r'"subject"\s*:', text)]
    out = []
    for a, b in zip(starts, starts[1:] + [len(text)]):
        part = text[a:b]
        head = {k: re.search(rf'"{k}"\s*:\s*"([^"\n]*)"', part) for k in ("subject", "topic")}
        found, pos = [], 0
        while (pos := part.find("{", pos)) >= 0:
            try:
                obj, end = dec.raw_decode(part, pos)
            except ValueError:
                pos += 1
                continue
            if isinstance(obj, dict) and "q" in obj:
                found.append(obj)
                pos = end
            else:
                pos += 1
        out.append({**{k: m.group(1) if m else "" for k, m in head.items()}, "questions": found,
                    "broken": max(0, len(re.findall(r'"q"\s*:', part)) - len(found))})
    return out


def add(block, pool, state):
    """(added, notes) for one block."""
    s, topic = subject_key(block.get("subject", "")), re.sub(r"^\d+[.)]\s*", "", str(block.get("topic", "")).strip())
    if s not in SUBJECTS or not topic:
        return 0, [f"block skipped: subject must be one of {', '.join(SUBJECTS)} and topic must be filled"]
    listed = jload(os.path.join(DIR, "topics.json")).get(s, [])
    topic = next((t for t in listed if t.casefold() == topic.casefold()), topic)    # capitals do not make a new topic
    good, notes = clean(block, english=s == "english")
    pairs, added, unsure = known_pairs(pool), 0, 0
    for q in good:
        if q.pop("_conf") != "high":
            unsure += 1
        elif is_duplicate(q, pairs, s in LANGUAGE):
            notes.append(f"repeat: {q['q'][:60]}")
        else:
            pool.append({"s": s, "topic": topic, **q, "src": "Gemini app",
                         "added": time.strftime("%Y-%m-%d"), "used": 0})
            pairs.append((toks(q["q"]), answer_key(q)))
            added += 1
    if unsure:
        notes.append(f"{unsure} left out because they were not marked high confidence")
    if added:
        state.setdefault("used", {}).setdefault(topic, []).append("app")
    return added, notes


def main():
    pool = read_bank(os.path.join(DIR, "pool.jsonl"))
    cfg = jload(os.path.join(DIR, "config.json"))
    state = jload(os.path.join(DIR, "state.json"), {"next": cfg["start_number"], "used": {}})
    with open(PASTE, encoding="utf-8-sig") as f:
        text = f.read().strip()
    found = blocks(text) if text else []
    report, bad = [], 0
    if not text:
        report.append("The paste file is empty. Nothing to add.")
    elif not any(b["questions"] for b in found):
        found = []
        report.append(f"No readable JSON in {PASTE}. Nothing added; your text stays in the file so you can fix it.")
        bad = 1
    for b in found:
        usable = subject_key(b["subject"]) in SUBJECTS and b["topic"].strip() and b["questions"]
        added, notes = add(b, pool, state)
        report.append(f"**{b['subject']} · {b['topic']}**: added {added} of {len(b['questions']) + b['broken']}")
        if b["broken"]:
            report.append(f"- {b['broken']} broken or cut-off question(s) dropped")
        report += [f"- {n}" for n in notes]
        if not usable:                      # a whole reply was unreadable: do not throw it away
            report.append("::warning::This reply could not be used. The file was NOT emptied.")
            bad = 1
    if found and not bad:
        open(PASTE, "w").close()
    save_pool(pool)
    jsave(os.path.join(DIR, "state.json"), state)

    topics = jload(os.path.join(DIR, "topics.json"))
    report += ["", "## Bank now (unused / needed for one set)"]
    report += [f"- {s}: {len(stock(pool, s))} / {split_of(cfg)[s]}" for s in SUBJECTS]
    report += ["", "## Next topics to paste into the prompt"]
    for s in SUBJECTS:
        report += [f"- {s}: {t}" for t in pick_topics(topics[s], state.get("used", {}), 3, set())]
    text = "\n".join(report) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
