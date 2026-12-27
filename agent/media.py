"""Voice-over, backgrounds, on-screen text and captions -> 1080x1920 MP4."""
import asyncio
import logging
import math
import random
import re
import shutil
import subprocess
import tempfile
import time
import wave
from functools import lru_cache
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps

from . import content, net, progress, voices
from .voices import is_devanagari
from .config import CFG, DATA, MUSIC, ROOT, VIDEOS, env

log = logging.getLogger("media")
W, H, FPS = 1080, 1920, 30
BACKGROUNDS = ROOT / "assets" / "backgrounds"
IMAGE_TYPES, CLIP_TYPES = (".jpg", ".jpeg", ".png", ".webp"), (".mp4", ".mov")
FONT_DIR = "/System/Library/Fonts/Supplemental/"
FONTS = {"head": [FONT_DIR + "Impact.ttf", FONT_DIR + "Arial Black.ttf"],
         "text": [FONT_DIR + "Arial Black.ttf", FONT_DIR + "Arial Bold.ttf"]}
FALLBACK_FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"]
PALETTES = [((255, 61, 113), (86, 11, 173)), ((0, 176, 155), (9, 32, 63)),
            ((255, 138, 0), (121, 24, 90)), ((47, 128, 237), (20, 10, 80))]
YELLOW, WHITE = (255, 221, 0), (255, 255, 255)
AGENT_UA = {"User-Agent": "social-agent/1.0"}


@lru_cache
def ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def run(*args):
    p = subprocess.run([ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", *map(str, args)],
                       capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError("ffmpeg failed: " + p.stderr[-800:])


def duration_of(path):
    p = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", p.stderr)
    if not m:
        raise RuntimeError(f"cannot read duration of {path}")
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])


async def _edge(text, path, voice):
    import edge_tts
    talk = edge_tts.Communicate(text, voice["edge_voice"], rate=voice["rate"], pitch=voice.get("pitch", "+0Hz"),
                                boundary="WordBoundary")
    words = []
    with open(path, "wb") as fh:
        async for part in talk.stream():
            if part["type"] == "audio":
                fh.write(part["data"])
            elif part["type"] == "WordBoundary":  # times are in 100-nanosecond units
                words.append((part["offset"] / 1e7, (part["offset"] + part["duration"]) / 1e7))
    return words


def speak(text, out_stem, voice=None):
    """Returns (audio file, [(start, end) per word] or [])."""
    voice = voice or CFG["voice"]
    if voice["engine"] == "edge":
        path = out_stem.with_suffix(".mp3")
        for attempt in range(3):  # the free service drops a connection now and then
            try:
                words = asyncio.run(_edge(text, path, voice))
                if path.stat().st_size:
                    return path, words
            except Exception as exc:
                log.warning("edge-tts attempt %d failed: %s", attempt + 1, str(exc)[:120])
                time.sleep(2 * attempt + 1)
        log.warning("using the offline macOS voice instead")
    if not shutil.which("say"):
        raise RuntimeError("no text-to-speech available")
    path = out_stem.with_suffix(".aiff")
    subprocess.run(["say", "-v", voice["say_voice"], "-o", str(path), "--", text], check=True)
    return path, []


@lru_cache(maxsize=32)
def font(size, kind="text"):
    for path in FONTS[kind] + FALLBACK_FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def wrap(draw, text, fnt, width):
    lines, line = [], ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if line and draw.textlength(candidate, font=fnt) > width:
            lines.append(line)
            line = word
        else:
            line = candidate
    return lines + [line] if line else lines


def fit(draw, text, size, kind, max_lines):
    fnt = font(size, kind)
    lines = wrap(draw, text, fnt, W - 180)
    while (len(lines) > max_lines or any(draw.textlength(l, font=fnt) > W - 140 for l in lines)) and size > 36:
        size -= 6
        fnt = font(size, kind)
        lines = wrap(draw, text, fnt, W - 180)
    return fnt, size, lines


HINDI_FONT = "Kohinoor Devanagari"
ASS_HEAD = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV
Style: head,{HINDI_FONT},144,&H000F0F0F,&H0000DDFF,&H0000DDFF,-1,3,20,0,5,110,110,0
Style: big,{HINDI_FONT},176,&H000F0F0F,&H0000DDFF,&H0000DDFF,-1,3,22,0,5,110,110,0
Style: cap,{HINDI_FONT},122,&H00FFFFFF,&H00000000,&H00000000,-1,1,8,0,5,90,90,0
Style: small,{HINDI_FONT},46,&H00FFFFFF,&H00000000,&H00000000,0,1,2,0,5,70,70,0

[Events]
Format: Layer, Start, End, Style, Text
"""


def plain(text):
    return re.sub(r"[{}\\\n\r]", " ", text)


def hindi_layer(out, events):
    """Transparent PNG drawn by ffmpeg's libass, which shapes Devanagari correctly (Pillow here cannot).
    events: (style, y, text) with text already escaped."""
    script = out.with_suffix(".ass")
    script.write_text(ASS_HEAD + "".join(
        f"Dialogue: 0,0:00:00.00,0:00:05.00,{style},{{\\pos({W // 2},{y})}}{text}\n" for style, y, text in events),
        encoding="utf-8")
    escaped = str(script).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    run("-f", "lavfi", "-i", f"color=c=black@0.0:s={W}x{H},format=rgba", "-vf",
        f"ass='{escaped}':alpha=1:shaping=complex", "-frames:v", "1", out)


def headline_layer(out, text, big, footer):
    """Big tilted-colour headline: each line on its own bright block."""
    if is_devanagari(text) or is_devanagari(footer):
        events = [("big" if big else "head", 560, plain(text))]
        if footer:
            events.append(("small", 1500, plain(footer)))
        return hindi_layer(out, events)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fnt, size, lines = fit(d, text, 150 if big else 112, "head", 4)
    step = int(size * 1.28)
    y = 560 - step * len(lines) // 2
    for n, line in enumerate(lines):
        width = d.textlength(line, font=fnt)
        x = (W - width) / 2
        fill, ink = ((YELLOW, (15, 15, 15)) if n % 2 == 0 else ((225, 29, 72), WHITE))
        d.rounded_rectangle([x - 30, y, x + width + 30, y + step - 12], radius=14, fill=fill)
        d.text((W / 2, y + (step - 12) / 2), line, font=fnt, fill=ink, anchor="mm")
        y += step
    for n, line in enumerate(wrap(d, footer, font(30), W - 140)):
        d.text((W / 2, 1490 + n * 42), line, font=font(30), fill=(255, 255, 255, 220), anchor="mm",
               stroke_width=2, stroke_fill=(0, 0, 0))
    img.save(out)


def make_cover(still, text, out):
    """1080x1920 title card. The text sits in the middle, which survives Instagram's grid crop."""
    with Image.open(still) as src:
        img = ImageOps.fit(src.convert("RGB"), (W, H))
    img = ImageEnhance.Brightness(img).enhance(0.55).convert("RGBA")
    if is_devanagari(text):
        layer = out.with_name(out.stem + "-text.png")
        hindi_layer(layer, [("small", 600, plain(CFG["general"]["channel_name"])), ("big", H // 2, plain(text))])
        with Image.open(layer) as words:
            img.alpha_composite(words.convert("RGBA"))
        layer.unlink()
        layer.with_suffix(".ass").unlink()
        img.convert("RGB").save(out)
        return
    d = ImageDraw.Draw(img)
    fnt, size, lines = fit(d, text.upper(), 140, "head", 5)
    step = int(size * 1.28)
    y = H // 2 - step * len(lines) // 2
    d.text((W / 2, y - 70), CFG["general"]["channel_name"], font=font(48), fill=WHITE, anchor="mm",
           stroke_width=3, stroke_fill=(0, 0, 0))
    for n, line in enumerate(lines):
        width = d.textlength(line, font=fnt)
        fill, ink = (YELLOW, (15, 15, 15)) if n % 2 == 0 else ((225, 29, 72), WHITE)
        d.rounded_rectangle([(W - width) / 2 - 30, y, (W + width) / 2 + 30, y + step - 12], radius=14, fill=fill)
        d.text((W / 2, y + (step - 12) / 2), line, font=fnt, fill=ink, anchor="mm")
        y += step
    img.convert("RGB").save(out)


def caption_layer(out, words, active):
    if any(map(is_devanagari, words)):
        marked = [f"{{\\c&H00DDFF&}}{plain(w)}{{\\c&HFFFFFF&}}" if n == active else plain(w) for n, w in enumerate(words)]
        return hindi_layer(out, [("cap", 1250, " ".join(marked))])
    """Outlined caption with the word being spoken highlighted."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fnt, size, lines = fit(d, " ".join(words), 88, "text", 2)
    step = int(size * 1.3)
    y = 1250 - step * len(lines) // 2
    index = 0
    for line in lines:
        x = (W - d.textlength(line, font=fnt)) / 2
        for word in line.split():
            d.text((x, y), word, font=fnt, fill=YELLOW if index == active else WHITE,
                   stroke_width=9, stroke_fill=(0, 0, 0))
            x += d.textlength(word + " ", font=fnt)
            index += 1
        y += step
    img.save(out)


def word_times(text, duration, timings):
    """(start, end) for every written word: from the voice engine if it matches, else by length."""
    words = text.split()
    if len(timings) == len(words):
        starts = [t[0] for t in timings]
    else:
        total = sum(len(w) + 1 for w in words) or 1
        starts, at = [], 0.0
        for w in words:
            starts.append(at)
            at += duration * (len(w) + 1) / total
    starts[:1] = [0.0]
    ends = starts[1:] + [duration]
    return [(round(a, 3), round(b, 3)) for a, b in zip(starts, ends)]


def gradient(out, palette, seed):
    top, bottom = palette
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)))
    rnd = random.Random(seed)
    shapes = Image.new("RGBA", img.size, (0, 0, 0, 0))
    g = ImageDraw.Draw(shapes)
    for _ in range(9):
        x, y, r = rnd.randrange(W), rnd.randrange(H), rnd.randrange(80, 420)
        g.ellipse([x - r, y - r, x + r, y + r], outline=(255, 255, 255, 40), width=rnd.randrange(6, 30))
    Image.alpha_composite(img.convert("RGBA"), shapes).convert("RGB").save(out)


def _download(url, out, limit=80_000_000, headers=None):
    if not url.startswith("https://"):
        raise RuntimeError("refusing a non-https download")
    with requests.get(url, stream=True, timeout=60, headers=headers or AGENT_UA) as dl:
        dl.raise_for_status()
        size = 0
        with open(out, "wb") as fh:
            for chunk in dl.iter_content(1 << 16):
                size += len(chunk)
                if size > limit:
                    raise RuntimeError("download too large")
                fh.write(chunk)
    return out


def _pexels(kind, query):
    key = env("PEXELS_API_KEY")
    if not key:
        return None
    url = "https://api.pexels.com/videos/search" if kind == "videos" else "https://api.pexels.com/v1/search"
    r = requests.get(url, headers={"Authorization": key}, timeout=30,
                     params={"query": query, "orientation": "portrait", "per_page": 8})
    r.raise_for_status()
    return r.json().get(kind, [])


def stock_clip(query, out, seen):
    """Free Pexels stock video. Returns None when there is no key or no match."""
    def fetch():
        for video in _pexels("videos", query) or []:
            files = [f for f in video["video_files"]
                     if f.get("file_type") == "video/mp4" and 700 <= (f.get("width") or 0) <= 1440]
            if video["id"] in seen or not files:
                continue
            _download(min(files, key=lambda f: abs(f["width"] - W))["link"], out)
            seen.add(video["id"])
            return out
        return None

    return net.first_that_works([("Pexels video", fetch)])


PEOPLE = re.compile(r"\b(person|people|man|men|woman|women|girl|boy|child|children|portrait|face|president|minister|"
                    r"secretary|senator|governor|mayor|speaker|speech|conference|ceremony|meeting|crowd)\b", re.I)


def shows_people(hit):
    """Free photos are of real people with no model release, so skip any that are labelled that way."""
    labels = " ".join([hit.get("title") or "", *(t.get("name", "") for t in hit.get("tags") or [])])
    return bool(PEOPLE.search(labels))


def _save_photo(url, out):
    _download(url, out, 25_000_000)
    with Image.open(out) as img:
        img.convert("RGB").save(out, "JPEG", quality=92)
    return out


def _try_photos(candidates, out, seen):
    """candidates: [(id, url)]. Keep the first one that downloads."""
    for photo_id, url in candidates:
        if photo_id in seen:
            continue
        seen.add(photo_id)
        try:
            return _save_photo(url, out)
        except Exception as exc:
            log.warning("could not download a photo: %s", str(exc)[:100])
    return None


def _pexels_photo(query, out, seen):
    return _try_photos([(p["id"], p["src"]["large2x"]) for p in _pexels("photos", query) or []], out, seen)


def _openverse(query, out, seen):
    r = requests.get("https://api.openverse.org/v1/images/", headers=AGENT_UA, timeout=20,
                     params={"q": query, "license": "cc0,pdm", "page_size": 12, "mature": "false"})
    r.raise_for_status()
    return _try_photos([(h["id"], h["url"]) for h in r.json().get("results", [])
                        if (h.get("width") or 0) >= 900 and (h.get("height") or 0) >= 700 and not shows_people(h)], out, seen)


def _wikimedia(query, out, seen):
    r = requests.get("https://commons.wikimedia.org/w/api.php", headers=AGENT_UA, timeout=20, params={
        "action": "query", "format": "json", "generator": "search", "gsrsearch": f"filetype:bitmap {query}",
        "gsrnamespace": 6, "gsrlimit": 30, "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1600})
    r.raise_for_status()
    found = []
    for page in r.json().get("query", {}).get("pages", {}).values():
        info = page["imageinfo"][0]
        meta = info.get("extmetadata", {})
        labels = f"{page['title']} {meta.get('Categories', {}).get('value', '')}".replace("_", " ")
        if (meta.get("LicenseShortName", {}).get("value") in ("CC0", "Public domain")  # free without credit
                and info.get("width", 0) >= 900 and info.get("height", 0) >= 700 and not PEOPLE.search(labels)):
            found.append((page["pageid"], info.get("thumburl") or info["url"]))
    return _try_photos(found, out, seen)


def stock_photo(query, out, seen):
    """A free photo: Pexels (with a key), then Openverse, then Wikimedia Commons."""
    words = re.findall(r"[A-Za-z]+", query)
    # free services limit requests, so keep what was fetched and reuse it
    cached = DATA / "photos" / (("-".join(words[:3]).lower() or "none") + ".jpg")
    if cached.is_file() and cached.name not in seen:
        seen.add(cached.name)
        shutil.copy(cached, out)
        return out
    for search in dict.fromkeys([" ".join(words[:3]), " ".join(words[:2]), words[0] if words else ""]):
        if not search:
            continue
        found = net.first_that_works([(name, lambda f=f: f(search, out, seen)) for name, f in
                                      (("Pexels photo", _pexels_photo), ("Openverse", _openverse),
                                       ("Wikimedia", _wikimedia))])
        if found:
            cached.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(out, cached)
            seen.add(cached.name)
            return out
    return None


def background(tmp, i, scene, palette, seen):
    """(file, is_video) chosen according to the style setting."""
    style = CFG.get("style", {}).get("background", "photos")
    if style == "mine":
        own = sorted(p for p in BACKGROUNDS.glob("*") if p.suffix.lower() in IMAGE_TYPES + CLIP_TYPES)
        if own:
            pick = own[i % len(own)]
            return pick, pick.suffix.lower() in CLIP_TYPES
    if style == "photos":
        query = scene.get("visual_query", "")
        clip = stock_clip(query, tmp / f"stock{i}.mp4", seen)
        if clip:
            return clip, True
        photo = stock_photo(query, tmp / f"photo{i}.jpg", seen)
        if photo:
            return photo, False
    gradient(tmp / f"bg{i}.png", palette, i)
    return tmp / f"bg{i}.png", False


def make_beat(out, seconds=8, rate=22050):
    """A small original upbeat loop (kick, hat, bass), so there is nothing to license."""
    rnd, step = random.Random(7), 60 / 112 / 2
    notes = [55.0, 55.0, 65.4, 49.0]
    frames = bytearray()
    for n in range(int(seconds * rate)):
        t = n / rate
        k = int(t / step)
        into = t - k * step
        kick = math.sin(2 * math.pi * (50 + 60 * math.exp(-into * 30)) * into) * math.exp(-into * 14) if k % 2 == 0 else 0
        hat = (rnd.random() * 2 - 1) * math.exp(-into * 60) * (0.35 if k % 2 else 0.12)
        bass = math.sin(2 * math.pi * notes[(k // 4) % 4] * t) * math.exp(-into * 5) * 0.5
        frames += int(max(-1, min(1, 0.6 * kick + 0.4 * hat + 0.6 * bass)) * 26000).to_bytes(2, "little", signed=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return out


def render_scene(tmp, i, scene, voice, timings, length, offset, total, palette, footer, seen, cover=None):
    source, is_video = background(tmp, i, scene, palette, seen)
    frames = int(length * FPS) + 1
    if is_video:
        inputs = ["-stream_loop", "-1", "-i", source]
        base = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                f"eq=brightness=-0.08:saturation=1.25,fps={FPS}[v0]")
    else:  # slow push in, then pull out on the next scene
        inputs = ["-loop", "1", "-framerate", str(FPS), "-i", source]
        zoom = f"1+0.16*on/{frames}" if i % 2 == 0 else f"1.16-0.16*on/{frames}"
        base = (f"[0:v]scale=1620:2880:force_original_aspect_ratio=increase,crop=1620:2880,"
                f"zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={FPS},"
                f"eq=brightness=-0.08:saturation=1.25[v0]")
    head = tmp / f"head{i}.png"
    headline_layer(head, scene["on_screen"].upper(), i == 0, footer)
    bar = tmp / "bar.png"
    Image.new("RGB", (W, 16), YELLOW).save(bar)
    inputs += ["-i", head, "-loop", "1", "-framerate", str(FPS), "-i", bar]
    chain = [base,
             "[v0][1:v]overlay=0:'if(lt(t,0.25),(0.25-t)*320,0)'[v1]",  # headline slides up
             f"[v1][2:v]overlay=x='-{W}+{W}*(t+{offset:.3f})/{total:.3f}':y=0:shortest=0[v2]"]  # progress bar
    words = scene["voiceover"].split()
    times = word_times(scene["voiceover"], length - 0.25, timings)
    layer, index, label = 3, 0, 2
    for start_word in range(0, len(words), 3):
        group = words[start_word:start_word + 3]
        for active in range(len(group)):
            png = tmp / f"cap{i}_{index}.png"
            caption_layer(png, group, active)
            start, end = times[index]
            inputs += ["-i", png]
            chain.append(f"[v{label}][{layer}:v]overlay=0:0:enable='gte(t,{start})*lt(t,{end})'[v{label + 1}]")
            layer, label, index = layer + 1, label + 1, index + 1
    if cover:  # first frames = cover, which Instagram and YouTube pick up as the thumbnail
        still = source
        if is_video:
            still = tmp / "still.png"
            run("-i", source, "-frames:v", "1", still)
        make_cover(still, cover[1], cover[0])
        inputs += ["-i", cover[0]]
        chain.append(f"[v{label}][{layer}:v]overlay=0:0:enable='lt(t,0.15)'[v{label + 1}]")
        layer, label = layer + 1, label + 1
    audio = f"[{layer}:a]apad[a]"
    extra = []
    if CFG.get("style", {}).get("sound_effects", True) and i:
        extra = ["-f", "lavfi", "-t", "0.35", "-i", "anoisesrc=color=pink:sample_rate=44100:amplitude=0.6"]
        audio = (f"[{layer + 1}:a]bandpass=f=1400:width_type=h:w=1800,afade=t=in:d=0.2,afade=t=out:st=0.2:d=0.15,"
                 f"volume=0.5[fx];[{layer}:a]apad[vo];[vo][fx]amix=inputs=2:duration=first:normalize=0[a]")
    out = tmp / f"scene{i}.mp4"
    run(*inputs, "-i", voice, *extra, "-filter_complex", ";".join(chain) + ";" + audio,
        "-map", f"[v{label}]", "-map", "[a]", "-t", f"{length:.3f}", "-r", FPS, "-c:v", "libx264",
        "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", "-ac", "2",
        "-b:a", "128k", out)
    return out


def music_track(tmp):
    choice = CFG.get("style", {}).get("music", "beat")
    if choice == "none":
        return None
    own = [p for p in MUSIC.glob("*") if p.suffix.lower() in (".mp3", ".m4a", ".wav", ".aac")]
    if choice == "mine" and own:
        return random.choice(own)
    return make_beat(tmp / "beat.wav")


def render(script, name, post_id=None):
    """Render a storyboard; returns (path, seconds)."""
    out = VIDEOS / f"{name}.mp4"
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        palette, seen = random.choice(PALETTES), set()
        voice = voices.settings_for(voices.current())
        hindi = voice["language"] == "hi"
        script["language"] = voice["language"]
        if hindi:
            voices.localise(script)
        spoken, lines = [], None
        total_scenes = len(script["scenes"])
        for i, scene in enumerate(script["scenes"]):
            progress.step(5 + 25 * i / total_scenes, f"Recording voice for scene {i + 1} of {total_scenes}")
            own = voices.recording(post_id, i)
            if own:
                spoken.append((own, []))
                continue
            lines = lines or voices.narration(script, voice["language"])
            audio, timings = speak(lines[i], tmp / f"voice{i}", voice)
            # word timings only fit when the captions are the text being spoken (not for Hinglish)
            spoken.append((audio, timings if voice["language"] in ("en", "hi") else []))
        lengths = [duration_of(a) + 0.25 for a, _ in spoken]
        footer = f"{CFG['general']['channel_name']}  •  {content.disclaimer(voice['language'])}"
        shown = [{**s, "voiceover": s["hi"], "on_screen": s["on_screen_hi"]} if hindi else s for s in script["scenes"]]
        script["cover"] = f"{name}-cover.png"
        card = (VIDEOS / script["cover"], (script.get("cover_hi") if hindi else script.get("cover_text")) or script.get("title") or shown[0]["on_screen"])
        scenes = []
        for i, s in enumerate(shown):
            progress.step(30 + 62 * i / total_scenes, f"Finding pictures and building scene {i + 1} of {total_scenes}")
            scenes.append(render_scene(tmp, i, s, spoken[i][0], spoken[i][1], lengths[i], sum(lengths[:i]), sum(lengths),
                                       palette, footer, seen, card if i == 0 else None))
        progress.step(93, "Joining scenes and adding music")
        listing = tmp / "list.txt"
        listing.write_text("".join(f"file '{p.name}'\n" for p in scenes))
        joined = tmp / "joined.mp4"
        run("-f", "concat", "-safe", "0", "-i", listing, "-c", "copy", joined)
        track = music_track(tmp)
        if track:
            run("-i", joined, "-stream_loop", "-1", "-i", track, "-filter_complex",
                "[1:a]volume=0.13[m];[0:a][m]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]",
                "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                "-movflags", "+faststart", out)
        else:
            run("-i", joined, "-c", "copy", "-movflags", "+faststart", out)
    return out, duration_of(out)
