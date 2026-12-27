"""Voice choices, Hindi / Hinglish narration and your own recordings."""
import json
import re

import requests

from . import llm
from .config import CFG, DATA

#        key: (label, edge voice, narration language, extra pitch in Hz, offline macOS voice)
VOICES = {
    "en-IN-PrabhatNeural": ("Indian (English, male)", "en-IN-PrabhatNeural", "en", 0, "Rishi"),
    "en-IN-NeerjaNeural": ("Indian (English, female)", "en-IN-NeerjaNeural", "en", 0, "Rishi"),
    "en-IN-NeerjaExpressiveNeural": ("Indian (English, female, expressive)", "en-IN-NeerjaExpressiveNeural", "en", 0, "Rishi"),
    "hi-male": ("Indian (Hindi, male)", "hi-IN-MadhurNeural", "hi", 0, "Lekha"),
    "hi-female": ("Indian (Hindi, female)", "hi-IN-SwaraNeural", "hi", 0, "Lekha"),
    "hinglish-male": ("Indian (Hinglish, male)", "hi-IN-MadhurNeural", "hinglish", 0, "Lekha"),
    "hinglish-female": ("Indian (Hinglish, female)", "hi-IN-SwaraNeural", "hinglish", 0, "Lekha"),
    "hi-child": ("Child (India, Hindi) - a raised-pitch adult voice", "hi-IN-SwaraNeural", "hi", 40, "Lekha"),
    "en-US-AnaNeural": ("Child (US English)", "en-US-AnaNeural", "en", 0, "Samantha"),
    "en-US-AndrewNeural": ("US English, male", "en-US-AndrewNeural", "en", 0, "Samantha"),
    "en-US-AvaNeural": ("US English, female", "en-US-AvaNeural", "en", 0, "Samantha"),
    "en-GB-RyanNeural": ("British English, male", "en-GB-RyanNeural", "en", 0, "Daniel"),
}
SAMPLES = {
    "en": "Namaste! Here is how I sound. Three money habits that can change your year.",
    "hi": "नमस्ते! मेरी आवाज़ ऐसी है। आज हम पैसे की तीन अच्छी आदतों के बारे में बात करेंगे।",
    "hinglish": "नमस्ते दोस्तों! आज हम money की तीन smart habits के बारे में बात करेंगे।",
}
AUDIO_TYPES = ("m4a", "mp3", "wav", "aac")


def current():
    key = CFG["voice"].get("preset") or CFG["voice"]["edge_voice"]
    return key if key in VOICES else "en-IN-PrabhatNeural"


def settings_for(key):
    """The dictionary media.speak() needs for one voice choice."""
    _, edge, language, extra, say = VOICES[key]
    base = int(re.sub(r"[^-\d]", "", CFG["voice"].get("pitch", "+0Hz")) or 0)
    return {**CFG["voice"], "edge_voice": edge, "say_voice": say, "language": language, "pitch": f"{base + extra:+d}Hz"}


def is_devanagari(text):
    return bool(re.search(r"[\u0900-\u097f]", text or ""))


def _rewrite(instruction, lines, share=1.0):
    """One model call that returns the same number of Devanagari lines, retried once."""
    schema = {"type": "object", "required": ["lines"], "properties": {"lines": {
        "type": "array", "items": {"type": "string"}, "minItems": len(lines), "maxItems": len(lines)}}}
    for temperature in (0.2, 0.5):
        try:
            out = llm.chat_json("You write narration for short videos in India. Reply with JSON only.",
                                f"{instruction}\n{json.dumps(lines, ensure_ascii=False)}", schema, temperature,
                                CFG["llm"].get("hindi_model"))["lines"]
        except (requests.HTTPError, ValueError, KeyError):
            continue
        if len(out) == len(lines) and sum(map(is_devanagari, out)) >= share * len(out):
            return out
    return None


def translate(lines, language):
    hindi = _rewrite("Translate each line into simple spoken Hindi in Devanagari script. Keep the meaning exactly, add "
                     "nothing, keep all numbers, names and money amounts. Same number of lines, same order.", lines)
    if not hindi:
        raise RuntimeError("The model did not return usable Hindi. Try Remake again.")
    if language == "hi":
        return hindi
    # small models write good Hindi but poor Hinglish in one step, so swap the formal words afterwards
    casual = _rewrite("These are Hindi sentences. Keep them in Devanagari, but replace formal or difficult Hindi words "
                      "with the everyday English word written in Devanagari (निधि -> फंड, आपातकालीन -> इमरजेंसी, "
                      "बचत -> सेविंग्स, आवेदन -> एप्लीकेशन, न्यूनतम -> मिनिमम, निवेश -> इन्वेस्टमेंट). Change nothing else.", hindi)
    return casual or hindi


# (English key in the script, Hindi key)
POST_TEXT = (("title", "title_hi"), ("caption", "caption_hi"), ("description", "description_hi"),
             ("cover_text", "cover_hi"))


def localise(script):
    """For a Hindi voice, everything the viewer reads is Hindi too. Only missing translations are made."""
    narration(script, "hi")
    wanted = []  # (where to store it, key, English)
    for scene in script["scenes"]:
        if not scene.get("on_screen_hi"):
            wanted.append((scene, "on_screen_hi", scene["on_screen"]))
    for english, hindi in POST_TEXT:
        text = script.get(english) or script.get("title")
        if text and not script.get(hindi):
            wanted.append((script, hindi, text))
    hooks = script.get("hooks") or []
    if hooks and len(script.get("hooks_hi") or []) != len(hooks):
        wanted += [(None, n, hook) for n, hook in enumerate(hooks)]
    if not wanted:
        return script
    hindi_hooks = list(hooks)
    for start in range(0, len(wanted), 6):  # small batches keep a small model on track
        batch = wanted[start:start + 6]
        out = _rewrite("Translate each line into simple Hindi in Devanagari script. These are headlines, titles and post "
                       "text. Keep the meaning, numbers and names. Keep headlines short. Same number of lines, same order.",
                       [text for _, _, text in batch], share=0.8)
        if not out:
            raise RuntimeError("The model did not return usable Hindi. Try again.")
        for (target, key, _), line in zip(batch, out):
            if target is None:
                hindi_hooks[key] = line
            else:
                target[key] = line
    if hooks:
        script["hooks_hi"] = hindi_hooks
    return script


def narration(script, language):
    """What the voice says for each scene. Translations are stored in the script so you can correct them."""
    scenes = script["scenes"]
    if language == "en":
        return [s["voiceover"] for s in scenes]
    if not all(s.get(language) for s in scenes):
        for scene, line in zip(scenes, translate([s["voiceover"] for s in scenes], language)):
            scene[language] = line
    return [s[language] for s in scenes]


def recording_dir(post_id):
    return DATA / "recordings" / f"post{int(post_id)}"


def recording(post_id, scene):
    if post_id is None or not CFG["voice"].get("use_recordings"):
        return None
    return next((p for ext in AUDIO_TYPES if (p := recording_dir(post_id) / f"scene{scene + 1}.{ext}").is_file()), None)
