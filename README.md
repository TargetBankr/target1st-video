# Target1st video

The repo does 3 things.

## 1 · Get the JSON

- **Manual:** make it in the PDF tool (app-tcl-101 > Export Video JSON), name it `<name>.done.json`, and upload it into the `jsons/` folder.
- **Gemini:**
  - Actions > **1A · Make JSON with Gemini (series)**: HSSC Group D + SSC 50-question sets. The files go to `series/ready/`.
  - Actions > **1B · Make JSON with Gemini (daily current affairs)**: a nightly news quiz. It's paused while the repo variable `DAILY_CA_PAUSED` is `true`.

## 2 · Build: YouTube video + reels + stories

Uploading a `.done.json` file starts **2 · Build video + reels + stories** by itself.

1. The YouTube video is built and put in **Releases**. Download the `.mp4` and the `-description.txt` file, then upload them to YouTube yourself.
2. If **Auto Instagram** is set to on in the PDF tool (meta `auto_reels: true`), the reels and stories are made from the same questions and built straight after. The voice is reused from the cache.

The reel/story promo (QR slide, voice line, caption line, hashtags) follows the video's exam: HARTRON, SSC, current affairs or Haryana Group D, read from the title (or set meta `exam`, e.g. `"exam": "HARTRON DEO"`). The QR codes come from the video's own QR links; the built-in Group D QR pictures are only used on Group D videos. No QR link for another exam = the promo is skipped (the log says so).

Hindi questions show a small English line under the question and options. The build translates them with the Gemini keys (screen only, the voice stays Hindi); if Gemini fails the video is built in Hindi only. To turn it off for a video set meta `"english": false`. You can also write your own with `"q_en"` and `"options_en"` (4 texts) on a question.

Old JSONs that don't have the switch only make the YouTube video. If you want reels from an old JSON, use Actions > **Extra · Make reels from an old JSON**.

### Telegram call

Every video asks viewers to join https://t.me/Target1steverywhere for a free PDF of its questions: a QR slide with a voice line (long videos: about 30% in and near the end; reels and stories: at the end). The long video's release also has `<name>-questions.pdf`: the bot posts it on Telegram 24 hours after the build. Meta `"telegram": false` turns it off (or give another `t.me` link); `"tg_say"` changes the voice line. Put the same link in your Instagram bio.

**The PDFs post themselves** (workflow "Tool · Post free PDFs to Telegram"). Once: add your bot to the channel as admin with "Post messages", and add its token as the repository secret `TELEGRAM_BOT_TOKEN`.

### Your own clips in a long video (Clips tab)

Page: https://targetbankr.github.io/target1st-video/#clips

Upload your videos with the Drive app into the folder **Target1st Clips**, then on the page pick the JSON, the start / middle / end clips and press Build. Record in 1080p, HDR off. Start and end clips replace the AI intro and outro; a middle clip plays after the question number you give. Clips stay in Drive and are never added to the repo. One-time setup: `tools/drive_clips.gs`. Clip choices are saved in `clips/<name>.clips.json`, and a later build of the same JSON uses them again.

## 3 · Post to Instagram

**3 · Post to Instagram** runs every hour and posts finished reels and stories in these slots (India time):
- Reels: 8:00, 13:00, 14:30, 19:30, 21:00
- Stories: 9:30, 14:30, 21:00

Repo variables (Settings > Secrets and variables > Actions > Variables):
- `SCHEDULED_POSTING = true` turns timed posting on.
- `IG_PAUSED = true` stops all posting.

## 3B · Post to Facebook

**3B · Post to Facebook** posts the same reels and stories to the Target1st Facebook Page, in the same slots. It's separate from Instagram (own list `fb/posted.json`, own switches), so if one breaks the other keeps going. It starts from the oldest reel.

Secrets: `FB_PAGE_TOKEN` (Page token) and `FB_PAGE_ID`. Variables:
- `FB_SCHEDULED_POSTING = true` turns timed posting on.
- `FB_PAUSED = true` stops Facebook posting only.
- `FB_CAPTION_LINE` (optional) adds one extra last line to every Facebook caption, for example the notes/mocks links.

YouTube upload is always done by hand.

## Folders

| Path | What |
|---|---|
| `jsons/` | your manual JSONs |
| `series/` | the Gemini series plan (`plan.json`, `base_meta.json`) and the made sets (`ready/`) |
| `daily/` | current affairs files |
| `reels/` | reel and story JSONs (made by the workflow, don't edit them) |
| `build.py`, `fx.py` | the video builder |
| `tools/` | the reel maker, the Instagram poster and the Gemini makers |
| `assets/` | QR images, music |
| `ig/posted.json` | what has already been posted to Instagram (the workflow updates it) |
| `fb/posted.json` | what has already been posted to Facebook |

Other workflows: **Tool · Delete files** (bulk delete, for example `jsons/*.done.json`) and **Tool · Refresh Instagram token** (runs by itself every 2 weeks).
