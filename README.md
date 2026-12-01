# Video Renderer (free stack, runs on GitHub Actions)

Turns the scene plan from the n8n "Daily Tech Video Agent" into a vertical 1080x1920 explainer video
for YouTube Shorts and Instagram Reels.

Stack: edge-tts (voice) + headless Chromium (animation) + ffmpeg (editing/mixing) + numpy (sound effects). All free.

## Setup
1. Public GitHub repo, upload everything in this folder (keep `.github/workflows/render.yml` and the `fonts/` folder).
2. Fine-grained token with **Actions: Read and write** on this repo, used in n8n as `Authorization: Bearer <token>`.
3. Optional: add background music files to `music/` (see `music/README.txt`).
4. Optional photo backdrops: free key from pexels.com/api, then repo Settings > Secrets and variables > Actions > new secret `PEXELS_API_KEY`.

## Test it
Actions tab > Render video > Run workflow. Paste `sample_scenes.json` into `scenes_json`, any number for `row_id`.

## Scene types (field `type`)
| type | payload | use it for |
|---|---|---|
| `hook` | `hook:{big, emoji}` | opening question / problem, big animated text |
| `diagram` | `diagram:{nodes, steps}` | architecture and data flow (icons, arrows, packets) |
| `sequence` | `sequence:{actors, messages}` | sequence diagrams (calls and dashed returns) |
| `stage` | `stage:{entities, actions, meters, split, panel_titles}` | real-life analogies and A-vs-B comparisons: emoji characters that move, grow, clone, say things, throw items, with load meters |
| `layers` | `layers:{items, steps}` | stacked layers with a packet travelling through them |
| `code` | `code:{title, lines, highlight}` | typed terminal or code snippet with highlighted lines |
| `recap` | `recap:{points}` | checklist summary |

Every scene also has `narration_hinglish` (Roman script, shown as captions), `narration_tts` (Hindi in Devanagari plus English terms, voice only),
`emotion` (excited, curious, serious, calm, emphasis), `on_screen_text`, `layer`, `duration_sec`, optional `bg_query` (photo backdrop search words).
Any emoji can be used as an icon. Missing `at` timings are spaced automatically.

## Voice
- Each sentence is synthesised separately with its own rate and pitch (emotion + small random variation, questions rise), then
  leading/trailing silence is trimmed and sentences are joined with short natural pauses. A broadcast chain (compressor, EQ, loudness) is applied.
- Scene length follows the voice, so there are no dead gaps. Captions highlight words using per-sentence timing.
- Env vars: `TTS_VOICE_HI` (default hi-IN-MadhurNeural, try hi-IN-SwaraNeural), `TTS_RATE`, `MUSIC_VOLUME`, `SFX_VOLUME`, `VIDEO_FORMAT` (portrait/landscape), `FPS`.

## Local run
    pip install -r requirements.txt && python -m playwright install chromium
    python render.py --scenes sample_scenes.json --out out/video.mp4
Needs ffmpeg.
