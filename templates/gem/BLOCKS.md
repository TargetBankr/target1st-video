# Block videos (one engine for every video type)

A JSON with `"blocks"` (instead of `"questions"` or `"scenes"`) builds a block video. Voice engines, key slots, queue file names
(`.done+15m`, `.done@1335`), reels/stories and releases all work as before. Pictures go in `topics/<name>/` (or meta `images`),
only the `sketch`, `callout` and `story` (optional) blocks need them.

Checks run before any voice is made (unknown block, missing field, wrong answer letter, 3 same blocks in a row,
6 blocks without viewer activity, text too long). Errors stop the build, so no credits are spent.

## meta
`title`, `template` (sketch | concept | update | strategy), `tts`, `images`, `intro`, `outro`, `themes` (list: paper, mint, chalk,
blueprint, news, sunset), `voice_mood` (off = default, plain text only; structured or tags can make Gemini read the direction aloud; a different mood per block type, see MOODS in blocks.py), `styles` (mood per block type), `captions` (false = off),
`countdown` (default 5 s for mcq), `block_gap`, `music`, `sfx`, `render_workers`, `telegram`.

## Blocks
Text can be `"shown || spoken"`, `**word**` is highlighted. `pyq` on any block adds a stamp "X में पूछा गया" (real past papers only).

| type | fields |
|---|---|
| hook | text, sub, emoji, say |
| level | name (adds a level map + LEVEL n in the top bar) |
| sketch | image, title, points[], icons[], trick, pyq |
| callout | image, title, spots[{spot: top-left..bottom-right/center, label, say, zoom}] |
| points | title, points[], icons[] |
| flow | title, steps[] |
| compare | title, left{head,items}, right{head,items}, mode: vs / myth / dodont |
| timeline | title, events[{year,text}] |
| table | title, cols[], rows[[..] or {cells,say}], highlight (row no.), note |
| chart | title, unit, bars[{label,value,say}], highlight (bar no.), note |
| count | prefix, value, suffix, label, say |
| checklist | title, items[] |
| mnemonic | title, trick, parts[{key,text}] |
| flip | cards[{front,back}] |
| mcq | q, options[4], answer A-D, why |
| rapid | items[{q,a}], secs (3) |
| blank | text with ___, answer, why |
| spot | wrong, wrong_word, right, why |
| odd | options[4], answer, why |
| match | pairs[[left,right]] |
| pause | q, reveal, reveal_say, secs |
| poll | q, a, b |
| trap | title, wrong, right |
| story | title, lines[{who,text}], image (optional background) |
| recap | title, items[] |
| cta | title, text, link (QR is drawn) |

Intro and outro are automatic (the outro shows "your score ? / N" for the questions in the video).

## Templates (look + rhythm)
- **sketch**: GK topic with pictures. hook, level, sketch, callout, mcq/match/blank/spot, recap.
- **concept**: one concept. hook, story, points, flow, compare, trap, mcq, mnemonic, recap.
- **update**: cutoff / vacancy / date news. count, table, chart, poll, checklist, cta. Zero pictures.
- **strategy**: plan / mistakes. hook, story, timeline, checklist, compare(myth), pause, poll, cta. Zero pictures.

Examples to copy: `templates/examples/`. Gemini Gem: `templates/gem/`.
Test: Actions > build > file `templates/examples/strategy-30-days.json`, limit 4.
