# Video Renderer (free: edge-tts + Chromium + ffmpeg, runs on GitHub Actions)

Takes the scene plan produced by the n8n "Daily Tech Video Agent" and renders an animated, narrated MP4.

## Setup (5 minutes)
1. Create a **public** GitHub repo (public = unlimited free Actions minutes and shareable release links).
2. Upload everything in this folder to it (keep `.github/workflows/render.yml`).
3. Create a fine-grained token: GitHub > Settings > Developer settings > Personal access tokens.
   Repository access: only this repo. Permission: **Actions: Read and write**.
4. In n8n, create a Header Auth credential: name `Authorization`, value `Bearer <token>`.
5. Tell Claude your `owner/repo`; the n8n workflow gets the "Render Video" step.

## Test it
Actions tab > "Render video" > Run workflow. Paste the contents of `sample_scenes.json` into `scenes_json`, any number for `row_id`. After about 5 to 10 minutes the MP4 appears under Releases.

## Local run
    pip install -r requirements.txt && python -m playwright install chromium
    python render.py --scenes sample_scenes.json --out out/video.mp4
Needs ffmpeg installed.

## Options (env vars)
- `VIDEO_FORMAT` default `portrait` (1080x1920, Shorts/Reels). Use `landscape` for 1920x1080.
- `TTS_VOICE_HI` default `hi-IN-MadhurNeural` (male). Try `hi-IN-SwaraNeural` for a female voice.
- `TTS_VOICE_EN` default `en-IN-NeerjaNeural`, used only if a scene has no `narration_tts`.
- `TTS_RATE` default `+4%`
- `FPS` default 24

## Scene format
Each scene: `narration_hinglish` (Roman script, shown as captions), `narration_tts` (Hindi words in Devanagari + English terms, used only for the voice), `on_screen_text`, `layer`, `duration_sec`, `diagram`.
`diagram.nodes`: `{id,label,icon,x,y,at}` (x,y in percent). Icons: laptop phone server database cloud user lock cache queue cdn internet api gateway loadbalancer box key file clock shield mail check cross gear browser dns router storage worker.
`diagram.steps`: `link` (from,to,label), `packet` (from,to,label), `highlight` (node), `message` (node,label), each with `at` seconds. Timing is stretched automatically to match the voice length.
