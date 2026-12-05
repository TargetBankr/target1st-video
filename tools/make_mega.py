#!/usr/bin/env python3
"""YouTube question bank + 100-question MEGA REVISION HARYANA GROUP D JSONs.

    one topic -> 1 Gemini call writes ~30 questions -> 1 call checks them all with Google Search
              -> the ones that pass go into series/mega/pool.jsonl as unused ("used": 0)
    a set     =  35 Haryana + 35 India + 30 Science unused questions from the pool (no Gemini call), then marked used
              -> series/mega/ready/megaNN.json (+ .title.txt, .check.txt)

If the pool is too small for a set, batches are added first. The pool is saved after every batch, so a limit error
loses nothing that was already checked. New questions are compared with the pool, bank.jsonl and every repo JSON.

    python tools/make_mega.py                 # make 1 set (fills the pool first only if needed)
    python tools/make_mega.py --refill        # only top up the pool (config "pool": refill_batches, target_sets)
    python tools/make_mega.py --dry-run       # print the next prompt, call nothing, change nothing
    python tools/make_mega.py --fake          # offline test: made-up questions, DOES write files (use a copy of the repo)
"""
import argparse
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_series import (QuotaOut, ask_gemini, balance_answers, clean, fake_questions, get_keys,  # noqa: E402
                         answer_key, is_duplicate, load_bank, log, norm_title, toks, verify_batch)

DIR = "series/mega"
POOL = os.path.join(DIR, "pool.jsonl")
NAMES = {"haryana": "हरियाणा GK", "india": "भारत GK", "science": "विज्ञान", "hindi": "सामान्य हिंदी", "english": "English"}
TITLE_NAMES = {"haryana": "Haryana GK", "india": "Indian GK", "science": "Science", "hindi": "Hindi", "english": "English"}
LANGUAGE = ("hindi", "english")     # repeat check is stricter about "same", see is_duplicate
LAST = ("english",)                 # always at the end of a set (keeps the voice from slipping into a foreign accent)
ALIASES = {"haryana gk": "haryana", "हरियाणा": "haryana", "india gk": "india", "indian gk": "india", "भारत": "india",
           "विज्ञान": "science", "general science": "science", "हिंदी": "hindi", "हिन्दी": "hindi", "general hindi": "hindi",
           "eng": "english", "general english": "english", "अंग्रेज़ी": "english"}
SUBJECTS = {
    "haryana": ("हरियाणा GK", "सभी प्रश्न सीधे हरियाणा से जुड़े हों।"),
    "india": ("भारत GK (इतिहास, राजव्यवस्था, भूगोल, अर्थव्यवस्था, कला-संस्कृति, स्थैतिक GK)", "प्रश्न भारत/विश्व के स्थैतिक GK के हों, हरियाणा के नहीं।"),
    "science": ("सामान्य विज्ञान (भौतिकी, रसायन, जीव विज्ञान, कंप्यूटर की मूल बातें)", "NCERT कक्षा 6-10 स्तर के तथ्य और अवधारणाएँ।"),
    "hindi": ("सामान्य हिंदी (व्याकरण और शब्द-भंडार)", "प्रश्न हिंदी व्याकरण के हों; जिस शब्द पर प्रश्न है उसे एकल उद्धरण में लिखो।"),
    "english": ("General English (grammar and vocabulary)", "प्रश्न, विकल्प, points और trick का स्क्रीन वाला भाग अंग्रेज़ी में हो।"),
}
HINDI_RULE = "भाषा सरल हिंदी (देवनागरी)। RBI, DNA, SI जैसे संक्षेप अंग्रेज़ी में रहने दो।"
ENGLISH_RULE = ('प्रश्न, हर विकल्प, हर point और trick "English text || वही अंग्रेज़ी शब्द देवनागरी में (बोलने के लिए)" रूप में लिखो। '
                'स्क्रीन पर अंग्रेज़ी दिखेगी, आवाज़ देवनागरी वाला भाग पढ़ेगी। अक्षर-सीमा सिर्फ़ अंग्रेज़ी भाग पर है।')


def subject_key(name):
    """'Haryana', ' HINDI ', 'Indian GK' -> the one fixed key. Unknown names stay unknown (never a new subject)."""
    s = " ".join(str(name).split()).lower()
    return ALIASES.get(s, s)


def split_of(cfg):
    return {s: int(cfg["split"].get(s, 0)) for s in SUBJECTS}


def arrange(picked, rng):
    """Subjects mixed at random; the LAST subjects (English) mixed among themselves at the end."""
    head = [r for r in picked if r["s"] not in LAST]
    tail = [r for r in picked if r["s"] in LAST]
    rng.shuffle(head)
    rng.shuffle(tail)
    return head + tail

PROMPT = """तुम Target1st यूट्यूब चैनल के लिए HSSC CET / हरियाणा ग्रुप D परीक्षा के मौलिक (ORIGINAL) बहुविकल्पीय प्रश्न बनाने वाले विशेषज्ञ हो।
यह "मेगा रिवीजन" वीडियो है: सिर्फ़ वही महत्वपूर्ण तथ्य जो इस परीक्षा में बार-बार पूछे जाते हैं।

विषय: {subject}
इसी एक टॉपिक पर प्रश्न बनाओ (उससे सीधे जुड़े अलग-अलग तथ्य):
{topic}

{n} तक प्रश्न बनाओ। टॉपिक में उतने पक्के, अलग तथ्य न हों तो कम बनाओ, पर दोहराओ मत। सख्त नियम:
1. परीक्षा पैटर्न: HSSC ग्रुप D जैसे सीधे, एक-लाइन, तथ्य-आधारित प्रश्न ("किस जिले में", "किसने", "कब", "क्या कहलाता है", "किसका मात्रक")। कोई लंबा कथन-आधारित या उलझा प्रश्न नहीं।
2. करंट अफेयर्स बिल्कुल नहीं: पिछले 3 साल की घटनाएँ, नई योजनाएँ, ताज़ा नियुक्तियाँ, हाल के पुरस्कार/खेल परिणाम/रैंकिंग, "हाल ही में", "वर्तमान में", अभी के मंत्री/अधिकारी — कुछ भी नहीं। सिर्फ़ स्थैतिक, स्थापित, न बदलने वाले तथ्य।
3. {subject_rule}
4. {lang_rule}
5. जिस तथ्य पर 100% भरोसा न हो, उस पर प्रश्न मत बनाओ। जहाँ स्रोतों में मतभेद हो, वह तथ्य मत पूछो।
6. प्रश्न 150 अक्षर से कम। चार अलग-अलग छोटे विकल्प (हर एक 50 अक्षर से कम), गलत विकल्प असली और भ्रमित करने वाले। "उपरोक्त सभी", "इनमें से कोई नहीं", "A और B दोनों" मत रखो।
7. "answer" सिर्फ़ A, B, C या D।
8. "points": ठीक 3 छोटे बिंदु (हर एक 100 अक्षर से कम)। पहला: उत्तर सही क्यों। दूसरा-तीसरा: उसी टॉपिक के दो और परीक्षा-उपयोगी तथ्य।
9. "trick": छोटी याद रखने की ट्रिक या शॉर्टकट (100 अक्षर से कम)।
10. कठिनाई: 40% आसान, 40% मध्यम, 20% कठिन। एक ही तथ्य दो बार नहीं। शब्द अपने हों, कहीं से कॉपी नहीं।
11. कठिन-से-पढ़ने वाले चिह्न "स्क्रीन पर || बोलने में" रूप में लिखो।
{avoid}
सिर्फ़ यह JSON लौटाओ:
{{"questions": [{{"q": "...", "options": ["...", "...", "...", "..."], "answer": "A", "points": ["...", "...", "..."], "trick": "...", "conf": "high"}}]}}
"""


def jload(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def jsave(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")


def read_bank(path):
    rows = []
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            try:
                rows.append(json.loads(line))
            except Exception:
                pass
    return rows


def pick_topics(topics, used, k, taken):
    """k least-used topics, in list order among equals (so the list is walked through from the top)."""
    order = sorted(range(len(topics)), key=lambda i: (len(used.get(topics[i], [])), i))
    return [topics[i] for i in order if topics[i] not in taken][:k]


def save_pool(pool):
    tmp = POOL + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in pool:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, POOL)


def stock(pool, s):
    return [r for r in pool if r["s"] == s and not r.get("used")]


def known_pairs(pool):
    """(tokens, right answer) of every question already made anywhere: no repeats."""
    pairs = load_bank()
    pairs += [(toks(r["q"]), norm_title(r.get("a", "").split("||")[0])) for r in read_bank(os.path.join(DIR, "bank.jsonl"))]
    ready = os.path.join(DIR, "ready")
    for name in os.listdir(ready) if os.path.isdir(ready) else []:
        if name.endswith(".json"):
            pool = pool + jload(os.path.join(ready, name)).get("questions", [])
    pairs += [(toks(q["q"]), answer_key(q)) for q in pool]
    return pairs


def add_batch(skey, cfg, state, topics, pool, keys, args):
    """One topic: 1 writing call + 1 checking call. Returns how many questions went into the pool."""
    pend = os.path.join(DIR, "pending.json")    # written but not yet checked (an earlier run stopped at the check)
    saved = None if args.dry_run or args.fake else jload(pend, {})
    if saved:
        skey = saved["s"]
    subject, rule = SUBJECTS[skey]
    used = state.setdefault("used", {})
    topic = saved["topic"] if saved else pick_topics(topics[skey], used, 1, set())[0]
    n = int(cfg.get("pool", {}).get("batch", 30))
    old = [r["q"] for r in read_bank(os.path.join(DIR, "bank.jsonl")) + pool if r.get("topic") == topic]
    avoid = ("\nये प्रश्न पहले ही बन चुके हैं; इन्हें और इनसे मिलते-जुलते तथ्य दोबारा मत पूछो:\n"
             + "\n".join("- " + q[:60] for q in old[-90:]) + "\n") if old else ""
    prompt = PROMPT.format(subject=subject, subject_rule=rule, n=n, avoid=avoid, topic=topic,
                           lang_rule=ENGLISH_RULE if skey == "english" else HINDI_RULE)
    if args.dry_run:
        print(prompt)
        return 0
    slot = (len(used) + sum(map(len, used.values()))) % 5 + 1     # rotate the keys from batch to batch
    log(f"  [{skey}] {topic}")
    if saved:
        log(f"   checking {len(saved['questions'])} question(s) written earlier")
        good = saved["questions"]
        pairs = known_pairs(pool)
        fresh = [q for q in good if not is_duplicate(q, pairs, skey in LANGUAGE)]
    else:
        data = fake_questions(n, f"{skey}-{topic}-{len(pool)}") if args.fake else ask_gemini(prompt, keys, slot)
        good, problems = clean(data, english=skey == "english")
        pairs, fresh = known_pairs(pool), []
        for q in good:
            if is_duplicate(q, pairs, skey in LANGUAGE):
                continue
            fresh.append(q)
            pairs.append((toks(q["q"]), answer_key(q)))
        for p in problems[:4]:
            log("   dropped:", p)
        if fresh and not args.fake:
            jsave(pend, {"s": skey, "topic": topic, "questions": fresh})
    kept = []
    if fresh:
        if not args.fake:
            time.sleep(6)
        kept, _ = verify_batch(fresh, keys, slot, fake=args.fake)    # ONE searched check for the whole batch
    today = time.strftime("%Y-%m-%d")
    pool.extend({"s": skey, "topic": topic, "q": q["q"], "options": q["options"], "answer": q["answer"],
                 "points": q["points"], "trick": q.get("trick", ""), "src": q.get("_src", ""),
                 "added": today, "used": 0} for q in kept)
    used.setdefault(topic, []).append("pool")
    save_pool(pool)
    jsave(os.path.join(DIR, "state.json"), state)
    if os.path.exists(pend) and not (args.dry_run or args.fake):
        os.remove(pend)
    log(f"   written {len(good)}, new {len(fresh)}, passed the check {len(kept)}; unused {skey}: {len(stock(pool, skey))}")
    if not args.fake:
        time.sleep(6)
    return len(kept)


def fill(goal, max_batches, cfg, state, topics, pool, keys, args):
    """Add batches, emptiest subject first, until every subject has goal[s] unused questions or max_batches ran."""
    skip, empty = set(), {}
    if not (keys or args.fake or args.dry_run):
        skip.update(LANGUAGE)       # no key: do not sit through the retry waits for an optional subject
    for _ in range(max_batches):
        low = [s for s in goal if s not in skip and len(stock(pool, s)) < goal[s]]
        if not low:
            return
        s = min(low, key=lambda s: len(stock(pool, s)) / goal[s])
        try:
            got = add_batch(s, cfg, state, topics, pool, keys, args)
        except Exception as e:      # Hindi / English can be replaced by other subjects, so they never stop a set
            if s not in LANGUAGE:
                raise
            log(f"::warning::no new {s} questions: {type(e).__name__}: {e}")
            skip.add(s)
            continue
        if args.dry_run:
            return
        if s in LANGUAGE and not got:
            empty[s] = empty.get(s, 0) + 1
            if empty[s] >= 2:
                skip.add(s)


def replace_missing(split, pool):
    """Hindi / English short of questions -> their places go to the other subjects, one each in turn."""
    want = dict(split)
    others = [s for s in split if s not in LANGUAGE and split[s]]
    k = 0
    for s in LANGUAGE:
        short = max(0, want.get(s, 0) - len(stock(pool, s)))
        if not short or not others:
            continue
        want[s] -= short
        log(f"::warning::{s}: {short} question(s) short, replaced with {', '.join(others)}")
        for _ in range(short):
            want[others[k % len(others)]] += 1
            k += 1
    return want


def make_one(cfg, state, topics, pool, keys, args):
    split = split_of(cfg)
    fill(split, 18, cfg, state, topics, pool, keys, args)
    if args.dry_run:
        return None
    wanted = replace_missing(split, pool)
    if wanted != split:
        split = wanted
        fill(split, 18, cfg, state, topics, pool, keys, args)     # only if the others are now short too
    if any(len(stock(pool, s)) < split[s] for s in split):
        log("::error::not enough checked questions for a set yet ("
            + ", ".join(f"{s} {len(stock(pool, s))}/{split[s]}" for s in split) + "). They stay saved for the next run.")
        return None

    num = int(state.get("next") or cfg["start_number"])
    while not args.force and (os.path.exists(os.path.join(args.out_dir, f"mega{num:02d}.json"))
                              or os.path.exists(f"mega{num}.done.json") or os.path.exists(f"mega{num:02d}.done.json")):
        log(f"mega{num:02d} already exists, using the next number")
        num += 1
    sid = f"mega{num:02d}"
    path = os.path.join(args.out_dir, f"{sid}.json")
    picked = [r for s in SUBJECTS for r in stock(pool, s)[:split[s]]]    # oldest first
    picked = arrange(picked, random.Random(f"order-{sid}"))
    # copies: balance_answers moves options around
    allq = balance_answers([dict(r, options=list(r["options"])) for r in picked], random.Random(sid))

    meta = dict(cfg["meta"])
    slots = cfg.get("voice_key_slots") or [meta.get("key_slot", 1)]
    present = {q["s"] for q in allq}
    fmt = {"num": num, "set": num - int(cfg.get("set_offset", 0)), "n": len(allq),
           "subjects": ", ".join(TITLE_NAMES[s] for s in SUBJECTS if s in present)}
    meta.update({"title": cfg["title"].format(**fmt), "subtitle": cfg["subtitle"].format(**fmt),
                 "key_slot": int(slots[num % len(slots)])})
    questions = []
    for q in allq:
        item = {"q": q["q"], "options": q["options"], "answer": q["answer"], "points": q["points"]}
        if q.get("trick"):
            item["trick"] = q["trick"]
        questions.append(item)
    os.makedirs(args.out_dir, exist_ok=True)
    jsave(path, {"meta": meta, "questions": questions})

    with open(os.path.join(args.out_dir, f"{sid}.title.txt"), "w", encoding="utf-8") as f:
        f.write(meta["title"] + "\n\n")
        f.write(f"{meta['subtitle']} | हरियाणा ग्रुप D के {len(questions)} सबसे महत्वपूर्ण प्रश्न\n\n")
        for s in SUBJECTS:
            ts = dict.fromkeys(q["topic"] for q in allq if q["s"] == s)
            if not ts:
                continue
            f.write(f"{NAMES[s]}:\n" + "\n".join("• " + t for t in ts) + "\n\n")
        f.write("हर प्रश्न का उत्तर, जरूरी तथ्य और याद रखने की ट्रिक। वीडियो सेव करें और परीक्षा से पहले दोबारा देखें।\n")
    with open(os.path.join(args.out_dir, f"{sid}.check.txt"), "w", encoding="utf-8") as f:
        f.write(f"{sid}  {meta['title']}\n{len(questions)} प्रश्न Google Search से जाँचे गए।\n\n")
        for i, q in enumerate(allq, 1):
            f.write(f"Q{i} [{NAMES[q['s']]} · {q['topic']}]\n   {q['q']}\n"
                    f"   उत्तर ({q['answer']}): {q['options']['ABCD'.index(q['answer'])]}   [{q.get('src', '')}]\n\n")

    with open(os.path.join(DIR, "bank.jsonl"), "a", encoding="utf-8") as f:
        for q in allq:
            f.write(json.dumps({"set": num, "s": q["s"], "topic": q["topic"], "q": q["q"],
                                "a": q["options"]["ABCD".index(q["answer"])]}, ensure_ascii=False) + "\n")
    for r in picked:
        r["used"] = num
    save_pool(pool)
    state["next"] = num + 1
    jsave(os.path.join(DIR, "state.json"), state)
    log(f"  wrote {path} ({len(questions)} questions, key_slot {meta['key_slot']})")
    return path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", type=int, default=1)
    ap.add_argument("--refill", action="store_true", help="only top up the question pool")
    ap.add_argument("--number", type=int, default=0, help="start from this mega number instead of state.json's next")
    ap.add_argument("--out-dir", default=os.path.join(DIR, "ready"))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--made-list", default="")
    args = ap.parse_args()

    cfg = jload(os.path.join(DIR, "config.json"))
    topics = jload(os.path.join(DIR, "topics.json"))
    state = jload(os.path.join(DIR, "state.json"), {"next": cfg["start_number"], "used": {}})
    if args.number:
        state["next"] = args.number
    pool = read_bank(POOL)
    keys = get_keys()
    log(f"{len(keys)} Gemini key(s): slots {[k[0] for k in keys]}; unused in pool: "
        + ", ".join(f"{s} {len(stock(pool, s))}" for s in SUBJECTS))

    made, failed = [], False
    try:
        if args.refill:
            pc = cfg.get("pool", {})
            goal = {s: n * int(pc.get("target_sets", 5)) for s, n in split_of(cfg).items()}
            if keys or args.fake or args.dry_run:
                fill(goal, int(pc.get("refill_batches", 6)), cfg, state, topics, pool, keys, args)
        else:
            for _ in range(args.sets):
                p = make_one(cfg, state, topics, pool, keys, args)
                if not p:
                    failed = not args.dry_run
                    break
                made.append(p)
    except QuotaOut as e:
        log(f"::warning::{e}. Stopping; checked questions are saved. Run again after about 1:30 pm IST.")
        failed = True
    except Exception as e:
        log(f"::{'warning' if args.refill else 'error'}::stopped: {type(e).__name__}: {e}")
        failed = True
    if args.made_list:
        with open(args.made_list, "w") as f:
            f.write("".join(m + "\n" for m in made))
    log(f"made {len(made)} set(s); unused in pool: " + ", ".join(f"{s} {len(stock(pool, s))}" for s in SUBJECTS))
    return 1 if failed and not made and not args.refill else 0


if __name__ == "__main__":
    sys.exit(main())
