"""Settings and Sources pages of the dashboard."""
import json
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config, db
from .voices import VOICES, current
from .config import CFG

PRESETS = {
    "India": {"general": {"audience": "India", "audience_timezone": "Asia/Kolkata", "posting_hours": [8, 13, 18, 21]},
              "voice": {"preset": "en-IN-PrabhatNeural"}, "sources": {"geo": "IN"}},
    "United States": {"general": {"audience": "United States", "audience_timezone": "America/New_York",
                                  "posting_hours": [8, 12, 17, 20]},
                      "voice": {"preset": "en-US-AndrewNeural"}, "sources": {"geo": "US"}},
}
METHODS = {"rss": "RSS feed", "news": "Google News search of the site", "trends": "Google Trends",
           "reddit": "Reddit", "hackernews": "Hacker News", "youtube": "YouTube API", "link": "Link only (manual)"}


CHOICES = {
    "rate": ("Speaking speed", {"+0%": "Normal", "+12%": "Lively", "+22%": "Fast"}),
    "pitch": ("Voice pitch", {"-10Hz": "Deeper", "+0Hz": "Natural", "+15Hz": "Higher", "+35Hz": "Much higher"}),
    "background": ("Background", {"photos": "Free stock photos / video", "mine": "My own pictures (assets/backgrounds)",
                                  "plain": "Colour graphics only"}),
    "music": ("Music", {"beat": "Built-in upbeat loop", "mine": "My own tracks (assets/music)", "none": "No music"}),
}


def _select(name, current):
    label, options = CHOICES[name]
    body = "".join(f'<option value="{k}"{" selected" if k == current else ""}>{v}</option>' for k, v in options.items())
    return f'<p><b>{label}</b><br><select name="{name}">{body}</select></p>'


def _list(text):
    return [p.strip() for p in re.split(r"[,\n]", text) if p.strip()]


def settings_body(esc, form):
    g, v, s = CFG["general"], CFG["voice"], CFG["sources"]
    presets = " ".join(form("/preset", f"<button>Use {name} settings</button>", preset=name) for name in PRESETS)
    voices = "".join(f'<option value="{k}"{" selected" if k == current() else ""}>{info[0]}</option>'
                     for k, info in VOICES.items())

    def field(label, name, value, hint=""):
        return (f'<p><b>{label}</b><br><input name="{name}" style="width:100%" value="{esc(value)}">'
                f"<br><small>{hint}</small></p>")

    def area(label, name, value, hint=""):
        return (f'<p><b>{label}</b><br><textarea name="{name}" rows="2">{esc(", ".join(value))}</textarea>'
                f"<br><small>{hint}</small></p>")

    def section(title):
        return f'</div></div><div class="panel"><h3>{title}</h3><div class="grid">'

    inner = ('<div class="panel"><h3>Audience</h3><div class="grid">'
             + field("Channel name", "channel_name", g["channel_name"])
             + field("Audience country", "audience", g["audience"])
             + field("Country code for trends", "geo", s["geo"], "Two letters, e.g. IN")
             + field("Audience time zone", "audience_timezone", g["audience_timezone"], "e.g. Asia/Kolkata")
             + section("Posting schedule")
             + '<p><label><input type="checkbox" name="review_scripts" value="1"' + (" checked" if g.get("review_scripts", True) else "")
             + "> <b>Let me check scripts before videos are made</b></label></p>"
             + field("Posting hours (audience time)", "posting_hours", ", ".join(map(str, g["posting_hours"])), "0-23")
             + field("Videos per day", "posts_per_day", g["posts_per_day"], "1 to 3")
             + field("Create videos at (your computer's time)", "generate_at", g["generate_at"], "HH:MM")
             + section("Voice and look")
             + f'<p><b>Voice</b><br><select name="voice">{voices}</select><br><small>Hindi and Hinglish change the narration; on-screen text stays in English.</small></p>'
             + '<p><label><input type="checkbox" name="use_recordings" value="1"' + (" checked" if v.get("use_recordings") else "")
             + "> <b>Use my own voice recordings</b></label><br><small>Each draft on the Review page then gets an upload "
             "button per scene. Scenes without a recording use the voice above.</small></p>"
             + _select("rate", v["rate"]) + _select("pitch", v.get("pitch", "+0Hz"))
             + _select("background", CFG["style"]["background"]) + _select("music", CFG["style"]["music"])
             + '<p><label><input type="checkbox" name="sound_effects" value="1"'
             + (" checked" if CFG["style"]["sound_effects"] else "") + "> Whoosh sound between scenes</label></p>"
             + field("Disclaimer", "disclaimer", g["disclaimer"])
             + section("Topics to keep (comma separated keywords)")
             + "".join(area(n.replace("_", " ").title(), f"niche_{n}", w) for n, w in CFG["niches"].items())
             + area("Google News searches", "news_searches", s["news_searches"])
             + area("Reddit communities", "subreddits", s["subreddits"])
             + area("Instagram hashtags", "instagram_hashtags", s["instagram_hashtags"], "Needs Instagram connected")
             + "</div></div><button>Save settings</button>")
    samples = "".join(f'<p>{info[0]}<br><audio controls preload="none" src="/sample/{k}.mp3"></audio></p>'
                      for k, info in VOICES.items())
    return (f'<div class="actions" style="margin-bottom:14px">{presets}</div><details class="panel"><summary>🔊 Hear the '
            f'voices</summary><div class="grid">{samples}</div></details>' + form("/settings", inner))


def save_settings(data):
    """Validate everything first, then save. Raises ValueError with a readable message."""
    one = lambda k: data.get(k, [""])[0].strip()
    try:
        ZoneInfo(one("audience_timezone"))
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Unknown time zone. Example: Asia/Kolkata") from None
    hours = _list(one("posting_hours"))
    if not hours or not all(h.isdigit() and int(h) < 24 for h in hours):
        raise ValueError("Posting hours must be numbers from 0 to 23, e.g. 8, 13, 18, 21")
    if one("posts_per_day") not in ("1", "2", "3"):
        raise ValueError("Videos per day must be 1, 2 or 3")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", one("generate_at")):
        raise ValueError("Creation time must look like 06:00")
    if not re.fullmatch(r"[A-Za-z]{2}", one("geo")):
        raise ValueError("Country code must be two letters, e.g. IN")
    if one("voice") not in VOICES:
        raise ValueError("Pick a voice from the list")
    general = {k: one(k) or CFG["general"][k] for k in ("channel_name", "audience", "disclaimer")}
    config.save("general", {**general, "audience_timezone": one("audience_timezone"), "generate_at": one("generate_at"),
                            "posting_hours": sorted({int(h) for h in hours}), "posts_per_day": int(one("posts_per_day")),
                            "review_scripts": bool(one("review_scripts"))})
    picked = {}
    for name, (label, options) in CHOICES.items():
        current = CFG["voice" if name in ("rate", "pitch") else "style"].get(name)
        picked[name] = one(name) or current
        if picked[name] not in options and picked[name] != current:
            raise ValueError(f"Pick a value from the list for {label.lower()}")
    config.save("voice", {"preset": one("voice"), "rate": picked["rate"], "pitch": picked["pitch"],
                          "use_recordings": bool(one("use_recordings"))})
    config.save("style", {"background": picked["background"], "music": picked["music"],
                          "sound_effects": bool(one("sound_effects"))})
    config.save("niches", {n: [w.lower() for w in _list(one(f"niche_{n}"))] for n in CFG["niches"]})
    config.save("sources", {"geo": one("geo").upper(), "news_searches": _list(one("news_searches")),
                            "subreddits": [s.removeprefix("r/") for s in _list(one("subreddits"))
                                           if re.fullmatch(r"(r/)?\w+", s)],
                            "instagram_hashtags": [t.lstrip("#") for t in _list(one("instagram_hashtags"))]})


def apply_preset(name):
    for section, values in PRESETS.get(name, {}).items():
        config.save(section, values)


def sources_body(esc, form, link):
    status = json.loads(db.get_meta("source_status", "{}"))
    rows, category = "", None
    for i, s in enumerate(CFG["catalog"]):
        if s["category"] != category:
            category = s["category"]
            rows += f'<tr><th colspan="5">{esc(category)}</th></tr>'
        options = "".join(f'<option value="{k}"{" selected" if k == s["method"] else ""}>{label}</option>'
                          for k, label in METHODS.items())
        rows += (f'<tr><td><input type="checkbox" name="enabled" value="{i}"{" checked" if s["enabled"] else ""}></td>'
                 f'<td><input type="checkbox" name="daily" value="{i}"{" checked" if s["daily"] else ""}></td>'
                 f'<td>{link(s["url"], s["name"])}<br><small>{esc(s["purpose"])}</small></td>'
                 f'<td><select name="method_{i}">{options}</select><br><small>{esc(status.get(s["name"], ""))}</small></td>'
                 f'<td><label><input type="checkbox" name="delete" value="{i}"> delete</label></td></tr>')
    daily = "".join(f"<li>{link(s['url'], s['name'])}: {esc(s['purpose'])}</li>" for s in CFG["catalog"] if s["daily"])
    table = ('<div class="tablewrap"><table><tr><th>Use</th><th>Daily</th><th>Website</th><th>How it is read</th><th></th></tr>'
             f"{rows}</table></div><p><button>Save sources</button></p>")
    new = ('<div class="panel"><h3>Add a website</h3><p class="grid"><input name="name" placeholder="Name" required> '
           '<input name="url" placeholder="https://site.com" required> <input name="category" placeholder="Category"> '
           '<select name="method">' + "".join(f'<option value="{k}">{METHODS[k]}</option>' for k in ("news", "rss", "link"))
           + "</select> <button>Add</button></p><small>For an RSS feed, paste the feed address as the URL.</small></div>")
    return (f'<details class="panel"><summary>Daily research shortlist</summary><ol>{daily}</ol>'
            "<small>Daily sources rank higher. Link-only sites have no free automatic access here: open them yourself "
            'and paste what you find into "Remix a post you liked".</small></details>'
            + form("/sources", table) + form("/sources/add", new))


def save_sources(data):
    ticked = {k: set(data.get(k, [])) for k in ("enabled", "daily", "delete")}
    catalog = []
    for i, source in enumerate(CFG["catalog"]):
        key = str(i)
        if key in ticked["delete"]:
            continue
        method = data.get(f"method_{i}", [source["method"]])[0]
        method = method if method in METHODS else source["method"]
        catalog.append({**source, "method": method, "daily": key in ticked["daily"],
                        "enabled": key in ticked["enabled"] and method != "link"})
    config.save("catalog", catalog)


def add_source(data):
    one = lambda k: data.get(k, [""])[0].strip()
    name, url, method = one("name")[:60], one("url"), one("method")
    if not name or not re.match(r"https?://[^/\s]+\.[^\s]+$", url) or method not in ("news", "rss", "link"):
        raise ValueError("Give a name and a full address starting with https://")
    if any(s["name"].lower() == name.lower() for s in CFG["catalog"]):
        raise ValueError("A source with that name already exists")
    entry = {"name": name, "category": one("category") or "My sources", "url": url, "purpose": "Added by you",
             "method": method, "feed": url if method == "rss" else "", "daily": False, "enabled": method != "link"}
    catalog = CFG["catalog"] + [entry]
    order = list(dict.fromkeys(s["category"] for s in catalog))
    config.save("catalog", sorted(catalog, key=lambda s: order.index(s["category"])))
