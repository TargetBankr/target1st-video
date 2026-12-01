# Mega Revision (auto): Haryana Group D, 100 questions

Workflow: Actions > **1C · Mega Revision (auto)**. It runs by itself 2 times a day (about 1:50 pm and 7:00 pm IST), makes 1 set each time, and queues the video build.
To pause it, set the repo variable `MEGA_PAUSED = true`.

| File | What |
|---|---|
| `config.json` | meta copied from mega11 (voice, theme, QR, fillers, reels on), title/subtitle pattern, split 35 Haryana / 35 India / 30 Science, 3 topics per subject per set, voice key slots 3 and 4 (alternate) |
| `topics.json` | 112 Haryana GK, 108 India GK, 107 Science topics. Add or edit lines here. |
| `state.json` | next mega number + which set used which topic (the workflow updates it) |
| `bank.jsonl` | every question ever made here. New questions too close to these (or to any JSON in the repo) are dropped. |
| `ready/` | `megaNN.json` (video), `megaNN.title.txt` (YouTube title + description), `megaNN.check.txt` (spot-check list with sources) |

Each set takes the least-used topics, so all 100+ topics are used once before any topic comes back (about 36 sets = 18 days).
When a topic does come back, its old questions are sent to Gemini as "don't ask these" and checked against the bank.
No current affairs: static facts only, HSSC Group D one-line pattern, every question fact-checked with Google Search.
