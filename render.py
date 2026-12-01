#!/usr/bin/env python3
"""Render an animated, narrated vertical explainer video from a scenes JSON.
Free stack: edge-tts (voice), headless Chromium (animation), ffmpeg (audio/video), numpy (sound effects)."""
import argparse, asyncio, glob, json, math, os, pathlib, random, re, shutil, subprocess, sys, urllib.parse, urllib.request, wave

import numpy as np

HERE = pathlib.Path(__file__).parent.resolve()
VOICE_HI = os.environ.get("TTS_VOICE_HI", "hi-IN-MadhurNeural")
VOICE_EN = os.environ.get("TTS_VOICE_EN", "en-IN-NeerjaNeural")
BASE_RATE = int(os.environ.get("TTS_RATE", "4"))  # percent
FPS = int(os.environ.get("FPS", "24"))
FORMAT = os.environ.get("VIDEO_FORMAT", "portrait")
W, H = (1080, 1920) if FORMAT == "portrait" else (1920, 1080)
SR = 44100
SCENE_TAIL = 0.25  # seconds of breathing room after each scene
MUSIC_VOL = float(os.environ.get("MUSIC_VOLUME", "0.16"))
SFX_VOL = float(os.environ.get("SFX_VOLUME", "0.55"))
EMOTION = {  # (rate %, pitch Hz) offsets: gives each scene its own energy instead of one flat tone
    "excited": (8, 4), "curious": (2, 5), "serious": (-4, -3), "calm": (-2, 0), "emphasis": (3, 2), "neutral": (0, 0)}
KNOWN_TYPES = {"diagram", "sequence", "stage", "layers", "code", "recap", "hook"}


def run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        print("COMMAND FAILED:", " ".join(map(str, cmd)), flush=True)
        print(r.stderr[-3000:], flush=True)
        raise SystemExit(r.returncode)


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         check=True, capture_output=True, text=True).stdout.strip()
    return float(out)


# --------------------------------------------------------------------------- scene normalisation
def _space(items, start, end):
    """Give timing to items that lack 'at', spreading them evenly."""
    miss = [i for i in items if isinstance(i, dict) and i.get("at") is None]
    if not miss:
        return
    gap = max(end - start, 1.0) / (len(items) + 0.3)
    for n, it in enumerate(items):
        if isinstance(it, dict) and it.get("at") is None:
            it["at"] = round(start + n * gap, 2)


def normalize_scenes(scenes):
    out = []
    for n, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            continue
        dur = float(sc.get("duration_sec") or 8)
        sc["duration_sec"] = dur
        typ = sc.get("type") or ("diagram" if sc.get("diagram") else "diagram")
        sc["type"] = typ if typ in KNOWN_TYPES else "diagram"
        sc.setdefault("narration_hinglish", sc.get("narration") or "")
        sc["emotion"] = sc.get("emotion") if sc.get("emotion") in EMOTION else "neutral"
        if sc["type"] == "diagram":
            dg = sc.get("diagram") or {}
            sc["diagram"] = {"nodes": dg.get("nodes") or [], "steps": dg.get("steps") or []}
            _space(sc["diagram"]["steps"], 1.0, dur - 1.0)
        elif sc["type"] == "sequence":
            sq = sc.get("sequence") or {}
            sc["sequence"] = {"actors": sq.get("actors") or [], "messages": sq.get("messages") or []}
            _space(sc["sequence"]["messages"], 1.0, dur - 1.0)
        elif sc["type"] == "stage":
            st = sc.get("stage") or {}
            st.setdefault("entities", []); st.setdefault("actions", []); st.setdefault("meters", [])
            _space(st["actions"], 1.5, dur - 1.2)
            sc["stage"] = st
        elif sc["type"] == "layers":
            ly = sc.get("layers") or {}
            ly.setdefault("items", []); ly.setdefault("steps", [])
            _space(ly["steps"], 1.5, dur - 1.0)
            sc["layers"] = ly
        elif sc["type"] == "code":
            cd = sc.get("code") or {}
            cd.setdefault("lines", []); cd.setdefault("highlight", [])
            _space(cd["highlight"], 1.5, dur - 1.0)
            sc["code"] = cd
        elif sc["type"] == "recap":
            rc = sc.get("recap") or {}
            rc.setdefault("points", [])
            sc["recap"] = rc
        out.append(sc)
    return out


# --------------------------------------------------------------------------- voice
def split_sentences(text):
    parts = re.split(r"(?<=[.!?\u0964])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def pause_after(sentence):
    return 0.24 if sentence.endswith("?") else 0.17 if sentence.endswith("!") else 0.2


def read_wav(path):
    with wave.open(str(path), "rb") as wf:
        assert wf.getframerate() == SR and wf.getnchannels() == 1
        return np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def write_wav(path, data):
    data = np.clip(data, -1.0, 1.0)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(SR)
        wf.writeframes((data * 32767).astype(np.int16).tobytes())


TRIM = ("silenceremove=start_periods=1:start_silence=0.03:start_threshold=-42dB,areverse,"
        "silenceremove=start_periods=1:start_silence=0.04:start_threshold=-42dB,areverse")


def clean_clip(src, dst):
    """mp3 -> mono 44.1k wav with leading and trailing silence removed."""
    run(["ffmpeg", "-y", "-i", str(src), "-af", TRIM, "-ar", str(SR), "-ac", "1", str(dst)])


async def synth(edge_tts, text, voice, rate, pitch, path):
    last = None
    for _ in range(3):
        try:
            await edge_tts.Communicate(text, voice, rate=f"{rate:+d}%", pitch=f"{pitch:+d}Hz").save(str(path))
            return
        except Exception as exc:  # network hiccup: retry
            last = exc
            await asyncio.sleep(1.5)
    raise last


async def make_voice(scenes, work):
    import edge_tts
    rng = random.Random(7)
    voice_track, cursor = [], 0.0
    for i, sc in enumerate(scenes):
        tts_text = (sc.get("narration_tts") or "").strip()
        text = tts_text or (sc.get("narration_hinglish") or "").strip() or "."
        voice = VOICE_HI if tts_text else VOICE_EN
        er, ep = EMOTION[sc["emotion"]]
        sents = split_sentences(text) or [text]
        pieces, marks, t0 = [], [], 0.0
        for j, s in enumerate(sents):
            rate = BASE_RATE + er + rng.randint(-3, 3) + (3 if s.endswith("!") else 0)
            pitch = ep + rng.randint(-2, 2) + (5 if s.endswith("?") else 0) + (2 if s.endswith("!") else 0)
            raw, wav = work / f"v_{i:02d}_{j:02d}.mp3", work / f"v_{i:02d}_{j:02d}.wav"
            await synth(edge_tts, s, voice, rate, pitch, raw)
            clean_clip(raw, wav)
            clip = read_wav(wav)
            gap = np.zeros(int(pause_after(s) * SR), dtype=np.float32)
            marks.append([round(t0, 3), round(t0 + len(clip) / SR, 3)])
            pieces += [clip, gap]
            t0 += (len(clip) + len(gap)) / SR
        speech = np.concatenate(pieces)
        tail = np.zeros(int(SCENE_TAIL * SR), dtype=np.float32)
        scene_audio = np.concatenate([speech, tail])
        sc["_audio_arr"] = scene_audio
        sc["_total"] = max(len(scene_audio) / SR, 2.5)
        if sc["_total"] > len(scene_audio) / SR:
            scene_audio = np.concatenate([scene_audio, np.zeros(int((sc["_total"] - len(scene_audio) / SR) * SR), dtype=np.float32)])
            sc["_audio_arr"] = scene_audio
        sc["_start"] = cursor
        sc["caption_sec"] = len(speech) / SR
        sc["cap_marks"] = marks
        voice_track.append(scene_audio)
        cursor += sc["_total"]
        print(f"scene {i + 1}: {len(sents)} sentences, {sc['_total']:.1f}s", flush=True)
    return np.concatenate(voice_track)


# --------------------------------------------------------------------------- sound effects
def _env(n, atk, dec):
    e = np.ones(n, dtype=np.float32); a = max(int(atk * SR), 1)
    e[:a] = np.linspace(0, 1, a); e *= np.exp(-np.arange(n) / max(dec * SR, 1)).astype(np.float32)
    return e


def sfx_pop():
    n = int(0.16 * SR); t = np.arange(n) / SR; f = 520 + 380 * np.exp(-t * 28)
    return (np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.003, 0.045)).astype(np.float32)


def sfx_tick():
    n = int(0.05 * SR); t = np.arange(n) / SR
    return (np.sin(2 * np.pi * 1700 * t) * _env(n, 0.001, 0.012)).astype(np.float32)


def sfx_ding():
    n = int(0.6 * SR); t = np.arange(n) / SR
    return ((np.sin(2 * np.pi * 1320 * t) + 0.5 * np.sin(2 * np.pi * 1980 * t)) * _env(n, 0.002, 0.14) * 0.6).astype(np.float32)


def sfx_whoosh():
    n = int(0.42 * SR); rng = np.random.default_rng(3); noise = rng.standard_normal(n).astype(np.float32)
    out = np.zeros(n, dtype=np.float32); y = 0.0
    for i in range(n):  # one-pole low-pass whose cutoff sweeps upward
        a = 0.02 + 0.5 * (i / n) ** 1.5
        y += a * (noise[i] - y); out[i] = y
    env = np.sin(np.pi * np.linspace(0, 1, n)) ** 2
    return (out * env * 1.6).astype(np.float32)


def sfx_events(sc, k):
    """(time_in_scene, name) pairs matching what the animation does on screen."""
    ev = [(0.02, "whoosh")]
    t = sc["type"]
    if t == "diagram":
        for s in sc["diagram"]["steps"]:
            a = s.get("action"); at = float(s.get("at", 0)) * k
            if a == "packet": ev.append((at + float(s.get("dur", 1.3)) * k, "pop"))
            elif a == "link": ev.append((at + 0.5 * k, "tick"))
            elif a == "highlight": ev.append((at, "ding"))
            elif a == "message": ev.append((at, "pop"))
    elif t == "sequence":
        ev += [(float(m.get("at", 0)) * k + 0.45, "tick") for m in sc["sequence"]["messages"]]
    elif t == "stage":
        for a in sc["stage"]["actions"]:
            at = float(a.get("at", 0)) * k
            if a.get("action") in ("say", "clone"): ev.append((at, "pop"))
            elif a.get("action") == "items":
                ev += [(at + (i * float(a.get("gap", 0.28)) + float(a.get("dur", 0.9))) * k, "tick") for i in range(min(int(a.get("count", 5)), 14))]
            elif a.get("action") == "scale": ev.append((at, "ding"))
    elif t == "layers":
        ev += [(float(i) * 0.4 * k, "tick") for i in range(len(sc["layers"]["items"]))]
    elif t == "recap":
        ev += [((0.6 + i * 1.3) * k, "ding") for i in range(len(sc["recap"]["points"]))]
    return ev


def build_sfx(scenes, total_len):
    bank = {"pop": sfx_pop(), "tick": sfx_tick(), "ding": sfx_ding(), "whoosh": sfx_whoosh()}
    gain = {"pop": 0.7, "tick": 0.45, "ding": 0.35, "whoosh": 0.5}
    buf = np.zeros(int(total_len * SR) + SR, dtype=np.float32)
    for sc in scenes:
        k = sc["_total"] / sc["duration_sec"]
        for tt, name in sfx_events(sc, k):
            pos = int((sc["_start"] + tt) * SR); snd = bank[name] * gain[name]
            if 0 <= pos < len(buf):
                end = min(len(buf), pos + len(snd)); buf[pos:end] += snd[: end - pos]
    buf = buf[: int(total_len * SR)]
    peak = float(np.abs(buf).max()) if len(buf) else 0.0
    return buf / max(1.0, peak / 0.85)  # soft headroom so overlapping effects never clip


# --------------------------------------------------------------------------- mixing
def mix_audio(voice, sfx, total_len, work, out_wav):
    write_wav(work / "voice_raw.wav", voice)
    write_wav(work / "sfx.wav", sfx)
    run(["ffmpeg", "-y", "-i", str(work / "voice_raw.wav"), "-af",
         "highpass=f=70,acompressor=threshold=-21dB:ratio=3:attack=12:release=140:makeup=4,"
         "equalizer=f=3200:t=q:w=1.1:g=2,loudnorm=I=-15:TP=-1.5:LRA=9", "-ar", str(SR), str(work / "voice.wav")])
    tracks = sorted(glob.glob(str(HERE / "music" / "*.mp3")) + glob.glob(str(HERE / "music" / "*.wav")))
    if tracks:
        song = random.Random(int(total_len)).choice(tracks)
        fc = (f"[1:a]aloop=loop=-1:size=2000000000,atrim=0:{total_len:.2f},volume={MUSIC_VOL},"
              f"afade=t=in:d=1.5,afade=t=out:st={max(total_len - 2, 0):.2f}:d=2[m];"
              "[0:a]asplit[v1][v2];[m][v2]sidechaincompress=threshold=0.02:ratio=9:attack=15:release=450[md];"
              f"[2:a]volume={SFX_VOL}[fx];[v1][md][fx]amix=inputs=3:normalize=0:duration=first[out]")
        run(["ffmpeg", "-y", "-i", str(work / "voice.wav"), "-i", song, "-i", str(work / "sfx.wav"),
             "-filter_complex", fc, "-map", "[out]", "-ar", str(SR), str(out_wav)])
    else:
        fc = f"[1:a]volume={SFX_VOL}[fx];[0:a][fx]amix=inputs=2:normalize=0:duration=first[out]"
        run(["ffmpeg", "-y", "-i", str(work / "voice.wav"), "-i", str(work / "sfx.wav"),
             "-filter_complex", fc, "-map", "[out]", "-ar", str(SR), str(out_wav)])


# --------------------------------------------------------------------------- photo backdrops (optional, free Pexels key)
def fetch_backdrops(scenes, work):
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return
    used = 0
    for i, sc in enumerate(scenes):
        q = (sc.get("bg_query") or "").strip()
        if not q or used >= 3:
            continue
        try:
            url = "https://api.pexels.com/v1/search?" + urllib.parse.urlencode({"query": q, "orientation": "portrait", "per_page": 5})
            req = urllib.request.Request(url, headers={"Authorization": key, "User-Agent": "yt-automation"})
            data = json.load(urllib.request.urlopen(req, timeout=20))
            photos = data.get("photos") or []
            if not photos:
                continue
            img = work / f"bg_{i:02d}.jpg"
            urllib.request.urlretrieve(photos[0]["src"].get("large2x") or photos[0]["src"]["portrait"], str(img))
            sc["bg_image"] = img.resolve().as_uri(); used += 1
            print(f"scene {i + 1}: backdrop '{q}'", flush=True)
        except Exception as exc:
            print(f"scene {i + 1}: backdrop skipped ({exc})", flush=True)


# --------------------------------------------------------------------------- frames
async def make_frames(scenes, frames):
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--allow-file-access-from-files"])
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


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenes", required=True)
    ap.add_argument("--out", default="out/video.mp4")
    args = ap.parse_args()
    scenes = json.load(open(args.scenes, encoding="utf-8"))
    if isinstance(scenes, dict):
        scenes = scenes.get("scenes", [])
    scenes = normalize_scenes(scenes)
    if not scenes:
        sys.exit("No scenes found")
    out = pathlib.Path(args.out); out.parent.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path("work"); frames = work / "frames"
    shutil.rmtree(work, ignore_errors=True); frames.mkdir(parents=True)

    voice = await make_voice(scenes, work)
    total_len = len(voice) / SR
    sfx = build_sfx(scenes, total_len)
    audio = work / "final_audio.wav"
    mix_audio(voice, sfx, total_len, work, audio)
    fetch_backdrops(scenes, work)
    total_frames = await make_frames(scenes, frames)
    run(["ffmpeg", "-y", "-framerate", str(FPS), "-i", str(frames / "%06d.jpg"), "-i", str(audio),
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "medium", "-crf", "20",
         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(out)])
    shutil.copy(frames / f"{min(total_frames - 1, int(FPS * 3)):06d}.jpg", out.parent / "thumb.jpg")
    json.dump({"duration_sec": round(total_len, 1), "scenes": len(scenes)}, open(out.parent / "meta.json", "w"))
    print(f"Done: {out} ({total_len:.0f}s)")


if __name__ == "__main__":
    asyncio.run(main())
