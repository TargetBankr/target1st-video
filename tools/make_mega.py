#!/usr/bin/env python3
"""Make one (or more) 100-question MEGA REVISION HARYANA GROUP D JSONs with Gemini.

    series/mega/topics.json  (110+ topics each: haryana, india, science)
    series/mega/config.json  (meta copied from mega11, numbering, split 35/35/30, topics per subject)
    series/mega/state.json   (next number + which topics were already used)      <- updated by this script
    series/mega/bank.jsonl   (every question ever made here: never asked again)  <- updated by this script
        ->  series/mega/ready/megaNN.json  (+ .title.txt, .check.txt)

Each set takes the LEAST-used topics of every subject (3 each by default), so every set is on new topics until all 100+
are used once; only then does a topic come back, and even then the old questions of that topic are sent to Gemini as
"do not ask these" and every new question is checked against the bank + every JSON in the repo (duplicates dropped).
Every question is fact-checked with Google Search (make_series.py's checker); unconfirmed ones are dropped and replaced.
No current affairs: static, exam-pattern facts only.

    python tools/make_mega.py                 # make 1 set (the next number)
    python tools/make_mega.py --sets 2
    python tools/make_mega.py --dry-run       # show the topics + first prompt, call nothing, change nothing
    python tools/make_mega.py --fake --out-dir /tmp/x --no-save-state   # offline test
"""
import argparse
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_series import (QuotaOut, ask_gemini, balance_answers, clean, fake_questions, get_keys,  # noqa: E402
                         is_duplicate, load_bank, log, norm_title, toks, verify_batch)

DIR = "series/mega"
SUBJECTS = {
    "haryana": ("हरियाणा GK", "सभी प्रश्न सीधे हरियाणा से जुड़े हों।"),
    "india": ("भारत GK (इतिहास, राजव्यवस्था, भूगोल, अर्थव्यवस्था, कला-संस्कृति, स्थैतिक GK)", "प्रश्न भारत/विश्व के स्थैतिक GK के हों, हरियाणा के नहीं।"),
    "science": ("सामान्य विज्ञान (भौतिकी, रसायन, जीव विज्ञान, कंप्यूटर की मूल बातें)", "NCERT कक्षा 6-10 स्तर के तथ्य और अवधारणाएँ।"),
}

PROMPT = """तुम Target1st यूट्यूब चैनल के लिए HSSC CET / हरियाणा ग्रुप D परीक्षा के मौलिक (ORIGINAL) बहुविकल्पीय प्रश्न बनाने वाले विशेषज्ञ हो।
यह "मेगा रिवीजन" वीडियो है: सिर्फ़ वही महत्वपूर्ण तथ्य जो इस परीक्षा में बार-बार पूछे जाते हैं।

विषय: {subject}
इन टॉपिक पर लगभग बराबर प्रश्न बनाओ (हर प्रश्न में "t" = टॉपिक का नंबर):
{topics}

{n} प्रश्न बनाओ। सख्त नियम:
1. परीक्षा पैटर्न: HSSC ग्रुप D जैसे सीधे, एक-लाइन, तथ्य-आधारित प्रश्न ("किस जिले में", "किसने", "कब", "क्या कहलाता है", "किसका मात्रक")। कोई लंबा कथन-आधारित या उलझा प्रश्न नहीं।
2. करंट अफेयर्स बिल्कुल नहीं: पिछले 3 साल की घटनाएँ, नई योजनाएँ, ताज़ा नियुक्तियाँ, हाल के पुरस्कार/खेल परिणाम/रैंकिंग, "हाल ही में", "वर्तमान में", अभी के मंत्री/अधिकारी — कुछ भी नहीं। सिर्फ़ स्थैतिक, स्थापित, न बदलने वाले तथ्य।
3. {subject_rule}
4. भाषा सरल हिंदी (देवनागरी)। RBI, DNA, SI जैसे संक्षेप अंग्रेज़ी में रहने दो।
5. जिस तथ्य पर 100% भरोसा न हो, उस पर प्रश्न मत बनाओ। जहाँ स्रोतों में मतभेद हो, वह तथ्य मत पूछो।
6. प्रश्न 150 अक्षर से कम। चार अलग-अलग छोटे विकल्प (हर एक 50 अक्षर से कम), गलत विकल्प असली और भ्रमित करने वाले। "उपरोक्त सभी", "इनमें से कोई नहीं", "A और B दोनों" मत रखो।
7. "answer" सिर्फ़ A, B, C या D।
8. "points": ठीक 3 छोटे बिंदु (हर एक 100 अक्षर से कम)। पहला: उत्तर सही क्यों। दूसरा-तीसरा: उसी टॉपिक के दो और परीक्षा-उपयोगी तथ्य।
9. "trick": छोटी याद रखने की ट्रिक या शॉर्टकट (100 अक्षर से कम)।
10. कठिनाई: 40% आसान, 40% मध्यम, 20% कठिन। एक ही तथ्य दो बार नहीं। शब्द अपने हों, कहीं से कॉपी नहीं।
11. कठिन-से-पढ़ने वाले चिह्न "स्क्रीन पर || बोलने में" रूप में लिखो।
{avoid}
सिर्फ़ यह JSON लौटाओ:
{{"questions": [{{"t": 1, "q": "...", "options": ["...", "...", "...", "..."], "answer": "A", "points": ["...", "...", "..."], "trick": "...", "conf": "high"}}]}}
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


def make_subject(skey, topics, want, keys, first_slot, args, bank_pairs, bank_rows):
    subject, rule = SUBJECTS[skey]
    have, dropped = [], 0
    old = [r["q"] for r in bank_rows if r.get("topic") in topics]
    for rnd in range(1, 10):
        if len(have) >= want:
            break
        n = min(25, int((want - len(have)) * 1.5) + 5)
        stems = [h["q"][:60] for h in have] + old[-60:]
        avoid = ("\nये प्रश्न पहले ही बन चुके हैं; इन्हें और इनसे मिलते-जुलते तथ्य दोबारा मत पूछो, नए तथ्य चुनो:\n"
                 + "\n".join("- " + s for s in stems[-90:]) + "\n") if stems else ""
        prompt = PROMPT.format(subject=subject, subject_rule=rule, n=n, avoid=avoid,
                               topics="\n".join(f"{i}. {t}" for i, t in enumerate(topics, 1)))
        if args.dry_run:
            print(prompt)
            return None
        log(f"  [{skey}] round {rnd}: asking for {n} (have {len(have)}/{want})")
        data = fake_questions(n, f"{skey}-{rnd}-{topics[0]}") if args.fake else ask_gemini(prompt, keys, first_slot)
        raw = data.get("questions", []) if isinstance(data, dict) else []
        tmap = {}
        for q in raw:
            try:
                tmap[str(q.get("q", "")).strip()] = topics[int(q.get("t", 1)) - 1]
            except Exception:
                pass
        good, problems = clean(data)
        fresh, dup = [], 0
        for q in good:
            mine = [(toks(h["q"]), norm_title(h["options"]["ABCD".index(h["answer"])])) for h in have + fresh]
            if is_duplicate(q, bank_pairs) or is_duplicate(q, mine):
                dup += 1
                continue
            q["_topic"] = tmap.get(q["q"], topics[0])
            fresh.append(q)
        for p in problems[:4]:
            log("   dropped:", p)
        log(f"  [{skey}] +{len(good)} valid, {dup} duplicates dropped, {len(fresh)} to fact check")
        step = 13
        for i in range(0, len(fresh), step):
            if len(have) >= want:
                break
            chunk = fresh[i:i + step]
            if args.no_verify:
                kept, bad = chunk, 0
                for q in chunk:
                    q["_src"] = ""
            else:
                kept, bad = verify_batch(chunk, keys, first_slot, fake=args.fake)
                if not args.fake:
                    time.sleep(6)
            have.extend(kept[:want - len(have)])
            dropped += bad
            log(f"   fact check: {len(kept)} ok, {bad} dropped ({len(have)}/{want})")
        if not args.fake:
            time.sleep(6)
    return have, dropped


def make_one(cfg, state, topics, keys, args):
    num = int(state.get("next") or cfg["start_number"])
    while not args.force and (os.path.exists(os.path.join(args.out_dir, f"mega{num:02d}.json"))
                              or os.path.exists(f"mega{num}.done.json") or os.path.exists(f"mega{num:02d}.done.json")):
        log(f"mega{num:02d} already exists, using the next number")
        num += 1
    sid = f"mega{num:02d}"
    path = os.path.join(args.out_dir, f"{sid}.json")
    log(f"== {sid}")
    used = state.setdefault("used", {})
    k = int(cfg.get("topics_per_subject", 3))
    chosen = {s: pick_topics(topics[s], used, k, set()) for s in ("haryana", "india", "science")}
    for s, ts in chosen.items():
        log(f"  {s}: " + " | ".join(ts))

    bank_path = os.path.join(DIR, "bank.jsonl")
    bank_rows = read_bank(bank_path)
    bank_pairs = load_bank(skip_id=sid) + [(toks(r["q"]), norm_title(r.get("a", ""))) for r in bank_rows]
    for p in [os.path.join(DIR, "ready", f) for f in os.listdir(os.path.join(DIR, "ready"))] if os.path.isdir(os.path.join(DIR, "ready")) else []:
        if p.endswith(".json") and not p.endswith(f"{sid}.json"):
            try:
                for q in jload(p).get("questions", []):
                    bank_pairs.append((toks(q["q"]), norm_title(q["options"]["ABCD".index(q["answer"])])))
            except Exception:
                pass

    split = cfg["split"]
    first_slot = (num % 5) + 1
    allq, dropped, short = [], 0, []
    for s in ("haryana", "india", "science"):
        res = make_subject(s, chosen[s], int(split[s]), keys, first_slot, args, bank_pairs, bank_rows)
        if res is None:   # dry run
            return None, None
        got, bad = res
        dropped += bad
        if len(got) < int(split[s]) * 0.9:
            short.append(f"{s} {len(got)}/{split[s]}")
        for q in got:
            q["_subject"] = s
            bank_pairs.append((toks(q["q"]), norm_title(q["options"]["ABCD".index(q["answer"])])))
        allq += got
    want = int(cfg["questions"])
    if short or len(allq) < want * 0.95:
        log(f"::error::{sid}: not enough checked questions ({len(allq)}/{want}; short: {', '.join(short) or '-'}). Nothing written.")
        return None, sid
    allq = balance_answers(allq[:want], random.Random(sid))

    meta = dict(cfg["meta"])
    slots = cfg.get("voice_key_slots") or [meta.get("key_slot", 1)]
    meta.update({
        "title": cfg["title"].format(num=num, set=num - int(cfg.get("set_offset", 0)), n=len(allq)),
        "subtitle": cfg["subtitle"].format(num=num, set=num - int(cfg.get("set_offset", 0)), n=len(allq)),
        "key_slot": int(slots[num % len(slots)]),
    })
    questions = []
    for q in allq:
        item = {"q": q["q"], "options": q["options"], "answer": q["answer"], "points": q["points"]}
        if q.get("trick"):
            item["trick"] = q["trick"]
        questions.append(item)
    os.makedirs(args.out_dir, exist_ok=True)
    jsave(path, {"meta": meta, "questions": questions})

    names = {"haryana": "हरियाणा GK", "india": "भारत GK", "science": "विज्ञान"}
    with open(os.path.join(args.out_dir, f"{sid}.title.txt"), "w", encoding="utf-8") as f:
        f.write(meta["title"] + "\n\n")
        f.write(f"{meta['subtitle']} | हरियाणा ग्रुप D के {len(questions)} सबसे महत्वपूर्ण प्रश्न\n\n")
        for s in ("haryana", "india", "science"):
            f.write(f"{names[s]}:\n" + "\n".join("• " + t for t in chosen[s]) + "\n\n")
        f.write("हर प्रश्न का उत्तर, जरूरी तथ्य और याद रखने की ट्रिक। वीडियो सेव करें और परीक्षा से पहले दोबारा देखें।\n")
    with open(os.path.join(args.out_dir, f"{sid}.check.txt"), "w", encoding="utf-8") as f:
        f.write(f"{sid}  {meta['title']}\n{len(questions)} प्रश्न {'बिना जाँच के' if args.no_verify else 'Google Search से जाँचे गए'}; "
                f"{dropped} जाँच में हटाए गए।\n\n")
        for i, q in enumerate(allq, 1):
            f.write(f"Q{i} [{names[q['_subject']]} · {q.get('_topic', '')}]\n   {q['q']}\n"
                    f"   उत्तर ({q['answer']}): {q['options']['ABCD'.index(q['answer'])]}   [{q.get('_src', '')}]\n\n")

    if not args.no_save_state:
        with open(bank_path, "a", encoding="utf-8") as f:
            for q in allq:
                f.write(json.dumps({"set": num, "s": q["_subject"], "topic": q.get("_topic", ""), "q": q["q"],
                                    "a": q["options"]["ABCD".index(q["answer"])]}, ensure_ascii=False) + "\n")
        for ts in chosen.values():
            for t in ts:
                used.setdefault(t, []).append(num)
        state["next"] = num + 1
    log(f"  wrote {path} ({len(questions)} questions, key_slot {meta['key_slot']})")
    return path, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sets", type=int, default=1)
    ap.add_argument("--number", type=int, default=0, help="start from this mega number instead of state.json's next")
    ap.add_argument("--out-dir", default=os.path.join(DIR, "ready"))
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--no-save-state", action="store_true")
    ap.add_argument("--made-list", default="")
    args = ap.parse_args()

    cfg = jload(os.path.join(DIR, "config.json"))
    topics = jload(os.path.join(DIR, "topics.json"))
    state_path = os.path.join(DIR, "state.json")
    state = jload(state_path, {"next": cfg["start_number"], "used": {}})
    if args.number:
        state["next"] = args.number
    keys = get_keys()
    if not keys and not (args.fake or args.dry_run):
        log("::error::no GEMINI_API_KEY secret is set in this run")
        return 2
    log(f"{len(keys)} Gemini key(s): slots {[k[0] for k in keys]}")

    made, failed = [], []
    for _ in range(args.sets):
        try:
            p, bad = make_one(cfg, state, topics, keys, args)
        except QuotaOut as e:
            log(f"::warning::{e}. Stopping; run again after about 1:30 pm IST.")
            failed.append("quota")
            break
        except Exception as e:
            log(f"::error::set failed: {type(e).__name__}: {e}")
            failed.append(str(e))
            break
        if args.dry_run:
            return 0
        if p:
            made.append(p)
        else:
            failed.append(bad)
            break
        if not args.no_save_state:
            jsave(state_path, state)
    if args.made_list:
        with open(args.made_list, "w") as f:
            f.write("".join(m + "\n" for m in made))
    log(f"made {len(made)}, failed {len(failed)}")
    return 1 if failed and not made else 0


if __name__ == "__main__":
    sys.exit(main())
