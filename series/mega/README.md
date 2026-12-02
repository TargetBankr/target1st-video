# Mega Revision (auto): Haryana Group D, 100 questions

Workflow: Actions > **1C · Mega Revision (auto)**. The Google Apps Script timer starts it once a day (about 1:30 pm IST), it makes 1 set, and queues the video build.
To pause it, set the repo variable `MEGA_PAUSED = true`.

| File | What |
|---|---|
| `config.json` | meta copied from mega11 (voice, theme, QR, fillers, reels on), title/subtitle pattern, split 35 Haryana / 35 India / 30 Science, question bank sizes (`pool`), voice key slots 3 and 4 (alternate) |
| `topics.json` | 112 Haryana GK, 108 India GK, 107 Science topics. Add or edit lines here. |
| `state.json` | next mega number + which set used which topic (the workflow updates it) |
| `pool.jsonl` | YouTube question bank: checked questions with options, answer, points, trick, source. `used` = 0 or the mega number |
| `bank.jsonl` | every question ever made here. New questions too close to these (or to any JSON in the repo) are dropped. |
| `ready/` | `megaNN.json` (video), `megaNN.title.txt` (YouTube title + description), `megaNN.check.txt` (spot-check list with sources) |

**How it works:** one topic = 1 call that writes about 30 questions + 1 Google Search check of all of them. Passing questions go
into `pool.jsonl`. A set takes the oldest 35 Haryana + 35 India + 30 Science unused ones without any Gemini call. If the bank
is too small it is filled first. After the video is queued, up to `refill_batches` more batches are added.
Topics are taken least-used first. No current affairs: static facts only, HSSC Group D one-line pattern.
