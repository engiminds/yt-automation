#!/usr/bin/env python3
"""Render an animated explainer video from a scenes JSON (free: edge-tts + Chromium + ffmpeg)."""
import argparse, asyncio, json, os, pathlib, shutil, subprocess, sys

import edge_tts
from playwright.async_api import async_playwright

HERE = pathlib.Path(__file__).parent.resolve()
VOICE_HI = os.environ.get("TTS_VOICE_HI", "hi-IN-MadhurNeural")  # natural Hindi voice, reads English words well
VOICE_EN = os.environ.get("TTS_VOICE_EN", "en-IN-NeerjaNeural")  # fallback when no Hindi script is provided
RATE = os.environ.get("TTS_RATE", "+4%")
FPS = int(os.environ.get("FPS", "24"))
FORMAT = os.environ.get("VIDEO_FORMAT", "portrait")  # portrait (1080x1920, Shorts/Reels) or landscape (1920x1080)
PAD = 0.4  # silence after each scene (seconds)
W, H = (1080, 1920) if FORMAT == "portrait" else (1920, 1080)


def run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        print("COMMAND FAILED:", " ".join(cmd), flush=True)
        print(r.stderr[-3000:], flush=True)
        raise SystemExit(r.returncode)


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True).stdout.strip()
    return float(out)


def normalize_scenes(scenes):
    """Gemini sometimes omits step timings: space the steps evenly across the scene."""
    for sc in scenes:
        dur = float(sc.get("duration_sec") or 8)
        dg = sc.get("diagram") or {}
        steps = dg.get("steps") or []
        missing = [st for st in steps if st.get("at") is None]
        if missing:
            span = max(dur - 2.0, 2.0)
            gap = span / (len(steps) + 0.5)
            for i, st in enumerate(steps):
                if st.get("at") is None:
                    st["at"] = round(1.0 + i * gap, 2)
        sc["diagram"] = {"nodes": dg.get("nodes") or [], "steps": steps}
    return scenes


async def make_voice(scenes, work):
    for i, sc in enumerate(scenes):
        mp3 = work / f"voice_{i:02d}.mp3"
        tts_text = (sc.get("narration_tts") or "").strip()
        text = tts_text or (sc.get("narration_hinglish") or "").strip() or "."
        voice = VOICE_HI if tts_text else VOICE_EN
        await edge_tts.Communicate(text, voice, rate=RATE).save(str(mp3))
        sc["_audio"] = probe(mp3)
        sc["caption_sec"] = sc["_audio"]
        sc["_total"] = max(sc["_audio"] + PAD, 3.0)
        sc["_mp3"] = str(mp3)
        print(f"scene {i + 1}: voice {sc['_audio']:.1f}s", flush=True)


async def make_frames(scenes, frames):
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": W, "height": H})
        await page.goto(f"file://{HERE / 'player.html'}?w={W}&h={H}")
        await page.wait_for_function("window.__ready === true")
        clean = [{k: v for k, v in sc.items() if not k.startswith("_")} for sc in scenes]
        await page.evaluate("s => window.setScenes(s)", clean)
        n = 0
        for i, sc in enumerate(scenes):
            count = int(round(sc["_total"] * FPS))
            for f in range(count):
                await page.evaluate("([i, t, total]) => window.renderAt(i, t, total)", [i, f / FPS, sc["_total"]])
                await page.screenshot(path=str(frames / f"{n:06d}.jpg"), type="jpeg", quality=88)
                n += 1
            print(f"scene {i + 1}/{len(scenes)} frames done ({n} total)", flush=True)
        await browser.close()
    return n


def build_audio(scenes, work):
    lst = work / "audio_list.txt"
    with open(lst, "w") as fh:
        for i, sc in enumerate(scenes):
            seg = work / f"seg_{i:02d}.wav"
            run(["ffmpeg", "-y", "-i", sc["_mp3"], "-af", f"apad=whole_dur={sc['_total']:.3f}",
                 "-ar", "44100", "-ac", "2", str(seg)])
            fh.write(f"file '{seg.resolve()}'\n")
    full = work / "full.wav"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(full)])
    return full


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenes", required=True)
    ap.add_argument("--out", default="out/video.mp4")
    args = ap.parse_args()
    scenes = json.load(open(args.scenes, encoding="utf-8"))
    if isinstance(scenes, dict):
        scenes = scenes.get("scenes", [])
    if not scenes:
        sys.exit("No scenes found")
    scenes = normalize_scenes(scenes)
    out = pathlib.Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path("work"); frames = work / "frames"
    shutil.rmtree(work, ignore_errors=True); frames.mkdir(parents=True)

    await make_voice(scenes, work)
    total_frames = await make_frames(scenes, frames)
    audio = build_audio(scenes, work)
    run(["ffmpeg", "-y", "-framerate", str(FPS), "-i", str(frames / "%06d.jpg"), "-i", str(audio),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "20",
         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-shortest", str(out)])
    thumb_idx = min(total_frames - 1, int(FPS * 4))
    shutil.copy(frames / f"{thumb_idx:06d}.jpg", out.parent / "thumb.jpg")
    secs = sum(s["_total"] for s in scenes)
    json.dump({"duration_sec": round(secs, 1), "scenes": len(scenes)}, open(out.parent / "meta.json", "w"))
    print(f"Done: {out} ({secs:.0f}s)")


if __name__ == "__main__":
    asyncio.run(main())
