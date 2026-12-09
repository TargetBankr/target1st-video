# Topic videos (drawing animation + facts at the side)

## The 5 steps (phone)
1. In the Gemini app, paste the prompt below with your topic. You get two blocks: **FLOW** and **JSON**.
2. Paste the FLOW block into the Flow agent.
3. Download the pictures.
4. Open `topic-pictures.html` (in the repo root; save it to your phone), type the topic name, add the pictures, tap them in video order (1, 2, 3 ...) and press **Upload to GitHub**. It continues the numbering if the folder already has pictures. No token? Use **Download ZIP** and upload the files by hand into `topics/<name>/`.
5. Add the JSON as `jsons/<name>.done.json` and commit. The video appears in **Releases**.

Upload the pictures **before** the JSON. `<name>` must be the same in both places (for example `rivers`).
Quick test first: Actions > 2 · Build video + reels + stories > Run workflow, file `topics/sample.json`, limit `2`.

## Gemini prompt (copy all, change the first line)

```
TOPIC: हरियाणा की नदियाँ

You are making a Hindi topic video for HSSC CET Group D. Search the web and use only facts you can confirm from reliable sources. Leave out anything doubtful.

Give exactly two code blocks and nothing else.

BLOCK 1, titled FLOW: one prompt for an image agent. It starts with:
"Create N separate images, 16:9. Same style for all: hand-drawn educational sketch, clean black ink outlines, light flat colours, plain white background, no text, letters or numbers anywhere. No maps and no faces of real historical people. Name them 01, 02, 03 ... in this order."
Then a numbered list, one line per picture scene. For Haryanvi people say: Haryanvi daman, kurti and chunder for women; white dhoti-kurta and pagri for men.

BLOCK 2, titled JSON, in this shape:
{
 "meta": {"title": "...", "tts": "gemini", "gemini_voice": "Kore", "gemini_speed": 1.15, "gemini_batch": 2,
          "intro": "one spoken line: how many things the exam asks from this topic",
          "intro_points": ["2 short lines shown on the first card"]},
 "scenes": [
  {"image": "01", "title": "short heading", "say": "one spoken sentence introducing the picture",
   "points": ["on screen text with **key word** || spoken sentence that explains it"], "trick": "short memory trick"},
  {"quiz": {"q": "...", "options": ["..","..","..",".."], "answer": "B"}}
 ]
}
Rules: 15 picture scenes, numbered 01-15 in order, about 9 minutes in total. 3 points each, on screen text under 55 characters. A quiz after every 5 picture scenes (3 quizzes in all). Answers must not all be the same letter. trick is optional: only when it really helps.
```

## Settings (meta)
`music: false`, `music_volume` (default 0.35), `sfx: false`, `sfx_volume`, `countdown` (quiz seconds, default 3),
`images` (another picture folder), `outro`, `outro_points`, `tts` (gemini / sarvam / edge; Sarvam also needs `sarvam_model` and `sarvam_speaker` like your quiz JSONs), `key_slot`, `pronounce`.
Own music: put an mp3 in `assets/music/` (it is also used by quiz videos and reels).


## Newer settings (meta)

- `captions`: closed captions under the picture (navy band, amber line, key words in yellow). On by default; `"captions": false` turns them off.
- `facts_per_page`: facts on screen at once (default 4). A scene with more facts shows them in equal pages: the cards fade out together, the next page starts, the heading and picture stay.
- `countdown`: seconds of the quiz timer ring (default 5).
- `show || say` works in points, trick, quiz question and quiz options (shown text || spoken text).
- Aim for about 9 minutes: 16 picture scenes + 8 quizzes (see `topics/ready/haryana-rivers.json`).
