"""Local approval dashboard. Listens on 127.0.0.1 only."""
import html
import json
import re
import secrets
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from . import content, db, learn, media, pipeline, progress, publish, remix, trends, voices
from . import settings_pages as settings
from .config import CFG, DATA, VIDEOS

TOKEN = secrets.token_urlsafe(24)
esc = lambda v: html.escape(str(v if v is not None else ""), quote=True)

STYLE = (Path(__file__).parent / "style.css").read_text()
SCRIPT = (Path(__file__).parent / "dock.js").read_text()
NAV = [("/", "🎬", "Review"), ("/trends", "🔥", "Trends"), ("/schedule", "🗓️", "Schedule"),
       ("/performance", "📈", "Performance"), ("/sources", "🌐", "Sources"), ("/settings", "⚙️", "Settings")]


def when(ts):
    tz = ZoneInfo(CFG["general"]["audience_timezone"])
    local = datetime.fromtimestamp(ts).strftime("%a %d %b %H:%M")
    return f"{local} your time ({datetime.fromtimestamp(ts, tz):%H:%M} audience)"


def link(url, label):
    return f'<a href="{esc(url)}" target="_blank" rel="noreferrer">{esc(label)}</a>' if str(url).startswith(("http://", "https://")) else ""


def form(action, inner, **hidden):
    fields = "".join(f'<input type="hidden" name="{esc(k)}" value="{esc(v)}">' for k, v in {"token": TOKEN, **hidden}.items())
    return f'<form method="post" action="{action}" style="display:inline">{fields}{inner}</form>'


def layout(body, page="/", title="Review drafts"):
    state = progress.snapshot()
    status = (f'<span class="busy" id="busy"><i></i><span>Working on {state["videos"]} video(s): {state["percent"]}%</span></span>'
              if state["busy"] else '<span class="busy" id="busy"></span>')
    error = db.get_meta("last_error")
    waiting = [p.title() for p in CFG["general"]["platforms"] if not publish.configured(p)]
    notes = f'<div class="warn">{esc(error)}</div>' if error else ""
    if waiting:
        notes += (f'<p class="note">Not connected yet: {esc(" and ".join(waiting))}. You can still create, review and '
                  "download videos.</p>")
    menu = "".join(f'<a href="{url}"{" class=on" if url == page else ""}><span>{icon}</span>{name}</a>' for url, icon, name in NAV)
    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Social Agent</title><style>{STYLE}</style><div class="shell"><nav><div class="logo"><i>▶</i>Social Agent</div>{menu}</nav>
<main><div class="top"><h1>{esc(title)}</h1><div class="actions">{status}{form('/generate', '<button>✨ Generate now</button>')}</div></div>
{notes}{body}</main></div>
<aside id="dock"><button type="button" id="docktoggle">Activity</button><div id="dockbody"></div></aside>
<script>{SCRIPT}</script>
<script>document.querySelectorAll('input.rec').forEach(i=>i.onchange=async()=>{{const f=i.files[0],s=i.nextElementSibling;
s.textContent='uploading...';const r=await fetch(`/upload?post=${{i.dataset.post}}&scene=${{i.dataset.scene}}&name=${{encodeURIComponent(f.name)}}`,
{{method:'POST',headers:{{'X-Token':'{TOKEN}'}},body:f}});s.textContent=r.ok?'saved':'failed (use m4a, mp3, wav or aac under 15 MB)';}});
document.querySelectorAll('[data-confirm]').forEach(b=>b.onclick=()=>confirm(b.dataset.confirm));</script>"""


def stats():
    one = lambda sql: db.query(sql)[0]["n"] or 0
    tiles = [("Waiting for review", one("SELECT COUNT(*) n FROM posts WHERE status IN ('script','draft')")),
             ("Queued to post", one("SELECT COUNT(*) n FROM publications WHERE status IN ('pending','scheduled')")),
             ("Published", one("SELECT COUNT(*) n FROM publications WHERE status='published'")),
             ("Total views", one("SELECT SUM(views) n FROM metrics"))]
    return '<div class="stats">' + "".join(f'<div class="stat"><b>{v:,}</b><span>{k}</span></div>' for k, v in tiles) + "</div>"


def source_panel(post, script):
    text = script.get("source_text") or post["source_summary"] or post["source_title"]
    return (f'<div class="source"><h4>What the source says</h4><p>{link(post["source_url"], "Open the original")}</p>'
            f'<div class="sourcetext">{esc(text)}</div></div>')


def check_hint(text, source):
    found = sorted(content._numbers(text) - content._numbers(source)) + content.unsupported_words(text, source)
    return f'<div class="flag">Not in the source: {esc(", ".join(found))}</div>' if found else ""


def edit_form(post, script):
    """Source on the left, editable script on the right. Saving renders the video."""
    post_id = post["id"]
    source = script.get("source_text") or f"{post['source_title']} {post['source_summary']}"
    hindi = voices.settings_for(voices.current())["language"] == "hi"
    hooks, hooks_hi = script.get("hooks") or [], script.get("hooks_hi") or []
    opening = script["scenes"][0]["voiceover"]
    rows = ""
    if len(hooks) > 1:
        rows += "<h4>Choose the opening line</h4>"
        for n, h in enumerate(hooks):
            shown = f"{esc(hooks_hi[n])}<br><small>{esc(h)}</small>" if hindi and n < len(hooks_hi) else esc(h)
            rows += (f'<label class="hook"><input type="radio" name="hook" value="{n}"{" checked" if h == opening else ""}> '
                     f"{shown}{check_hint(h, source)}</label>")
    for i, scene in enumerate(script["scenes"]):
        rows += f'<div class="scene"><b>Scene {i + 1}</b>'
        if hindi and scene.get("hi"):
            rows += (f'<input name="on_screen_hi_{i}" value="{esc(scene.get("on_screen_hi", ""))}" title="Headline on screen">'
                     f'<textarea name="hi_{i}" rows="2">{esc(scene["hi"])}</textarea>'
                     "<small>English original (changing it makes new Hindi)</small>")
        rows += (f'<input name="on_screen_{i}" value="{esc(scene["on_screen"])}" title="Headline (English)">'
                 f'<textarea name="voiceover_{i}" rows="2">{esc(scene["voiceover"])}</textarea>'
                 f'{check_hint(scene["voiceover"] + " " + scene["on_screen"], source)}')
        if scene.get("hinglish"):
            rows += f'<small>Hinglish narration</small><textarea name="hinglish_{i}" rows="2">{esc(scene["hinglish"])}</textarea>'
        if CFG["voice"].get("use_recordings"):
            have = voices.recording(post_id, i)
            rows += (f'<small>Your recording</small> <input type="file" accept="audio/*" class="rec" data-post="{int(post_id)}" '
                     f'data-scene="{i + 1}"> <small>{"saved" if have else ""}</small>')
        rows += "</div>"
    rows += "<h4>Cover text</h4>"
    if hindi and script.get("cover_hi"):
        rows += f'<p><input name="cover_hi" value="{esc(script["cover_hi"])}"></p><small>English</small>'
    rows += f'<p><input name="cover_text" value="{esc(script.get("cover_text") or script["title"])}"></p>'
    label = "Make video" if post["status"] == "script" else "Save and remake video"
    return (f'<div class="compare">{source_panel(post, script)}<div>'
            + form("/remake", rows + f"<button>{label}</button>", id=post_id) + "</div></div>")


def apply_edits(script, data):
    """Copy the edited fields into the script. A typed change wins over the picked opening line,
    and changing the English drops the Hindi made from it."""
    one = lambda k: data.get(k, [""])[0].strip()
    hooks, hooks_hi, picked = script.get("hooks") or [], script.get("hooks_hi") or [], one("hook")
    for i, scene in enumerate(script["scenes"]):
        text, from_hook = one(f"voiceover_{i}"), None
        if i == 0 and (not text or text == scene["voiceover"]) and picked.isdigit() and int(picked) < len(hooks):
            text, from_hook = hooks[int(picked)], int(picked)
        if text and text != scene["voiceover"]:
            scene["voiceover"] = text
            scene.pop("hi", None)
            scene.pop("hinglish", None)
            if from_hook is not None and from_hook < len(hooks_hi):
                scene["hi"] = hooks_hi[from_hook]
        else:
            for language in ("hi", "hinglish"):
                changed = one(f"{language}_{i}")
                if changed and scene.get(language):
                    scene[language] = changed
        headline = one(f"on_screen_{i}")
        if headline and headline != scene["on_screen"]:
            scene["on_screen"] = headline
            scene.pop("on_screen_hi", None)
        elif one(f"on_screen_hi_{i}"):
            scene["on_screen_hi"] = one(f"on_screen_hi_{i}")
    cover = one("cover_text")
    if cover and cover != (script.get("cover_text") or script.get("title")):
        script["cover_text"] = cover
        script.pop("cover_hi", None)
    elif one("cover_hi"):
        script["cover_hi"] = one("cover_hi")


STATUS_FILTERS = {"review": "To approve", "all": "All videos", "posted": "Posted", "rejected": "Rejected"}
LIMITS = ("5", "10", "20", "all")


def status_of(post, publications, job):
    """(label, css class) shown on each video."""
    if job and job["state"] == "running":
        return f"Video creation in progress {job['item']}%", "publishing"
    if post["status"] == "rejected":
        return "Video rejected", "failed"
    states = {x["status"] for x in publications}
    if "published" in states:
        return "Video posted", "published"
    if states & {"pending", "publishing", "scheduled"}:
        return "Approved, waiting to post", "pending"
    if "failed" in states:
        return "Posting failed", "failed"
    if job and job["state"] == "failed":
        return "Video creation failed", "failed"
    if post["status"] == "script":
        return "Script ready to check", "pending"
    return "Video ready", "published"


def timing(script):
    parts = [(name, script.get(key)) for name, key in (("Script", "seconds_script"), ("Video", "seconds_video"))]
    parts = [(n, s) for n, s in parts if s is not None]
    if not parts:
        return ""
    text = " · ".join(f"{n} {progress.duration(s)}" for n, s in parts)
    if len(parts) > 1:
        text += f" · Total {progress.duration(sum(s for _, s in parts))}"
    return f'<p class="note">⏱ Time taken: {text}</p>'


def post_card(p, publications, job):
    s = json.loads(p["script"])
    label, css = status_of(p, publications, job)
    running = bool(job and job["state"] == "running")
    live = f' data-job-post="{int(p["id"])}"' if running else ""
    text = lambda key: esc(content.post_text(s, key))
    warnings = "".join(f'<div class="warn">⚠ {esc(w)}</div>' for w in json.loads(p["warnings"] or "[]"))
    created = datetime.fromtimestamp(p["created"]).strftime("%d %b %H:%M")
    head = (f'<h3>{text("title")}</h3><p><span class="chip {css}"{live}>{esc(label)}</span>'
            f'<span class="chip">{esc(p["niche"].replace("_", " "))}</span>'
            + (f'<span class="chip">{p["duration"]:.0f}s</span>' if p["duration"] else "")
            + f' <small>Created {created}</small></p>{timing(s)}'
            f'<p class="note">Source: {link(p["source_url"], p["source_title"])}</p>')
    if job and job["state"] == "failed" and p["status"] in ("script", "draft"):
        head += f'<div class="warn">Last attempt failed: {esc(job["error"])}</div>'
    open_post = p["status"] in ("script", "draft") and not publications and not running
    reject = form("/reject", '<button class="grey" data-confirm="Reject this draft?">Reject</button>', id=p["id"])
    if p["status"] == "script":
        body = warnings + edit_form(p, s) + f'<div class="actions">{reject}</div>' if open_post else ""
        return f'<div class="panel">{head}{body}</div>'
    cover = s.get("cover")
    if p["video"] and (VIDEOS / p["video"]).is_file():
        poster = f' poster="/cover/{esc(cover)}"' if cover else ""
        player = (f'<video controls preload="none"{poster} src="/video/{esc(p["video"])}"></video>'
                  f'<a href="/video/{esc(p["video"])}" download>⬇ Download MP4</a>'
                  + (f'<a href="/cover/{esc(cover)}" download>⬇ Cover image</a>' if cover else ""))
    else:
        player = '<p class="note">Video file removed.</p>'
    body = ""
    if open_post:
        boxes = "".join(f'<label><input type="checkbox" name="platform" value="{n}" checked> {n.title()}</label> '
                        for n in CFG["general"]["platforms"])
        editor = (f'<p>Title<br><input name="title" value="{text("title")}"></p>'
                  f'<p>Instagram caption<br><textarea name="caption" rows="3">{text("caption")}</textarea></p>'
                  f'<p>YouTube description<br><textarea name="description" rows="3">{text("description")}</textarea></p>'
                  f'<p>Hashtags (max 4)<br><input name="hashtags" value="{esc(" ".join(s["hashtags"]))}"></p>'
                  f'<p>{boxes}</p><p>Post at (your time, empty = best time)<br><input type="datetime-local" name="due"></p>'
                  '<button>Approve</button>')
        body = (warnings + f'<details><summary>Edit post text and approve</summary>{form("/approve", editor, id=p["id"])}</details>'
                f'<details><summary>Compare with source, edit script or cover</summary>{edit_form(p, s)}</details>'
                f'<div class="actions">{reject}</div>')
    return f'<div class="card"><div class="phone">{player}</div><div class="info">{head}{body}</div></div>'


def review_page(show="5", status="review"):
    show = show if show in LIMITS else "5"
    status = status if status in STATUS_FILTERS else "review"
    where = {"review": "p.status IN ('script','draft')", "all": "1=1", "rejected": "p.status='rejected'",
             "posted": "p.id IN (SELECT post_id FROM publications WHERE status='published')"}[status]
    limit = "" if show == "all" else f"LIMIT {int(show)}"
    total = db.query(f"SELECT COUNT(*) n FROM posts p WHERE {where}")[0]["n"]
    posts = db.query(f"""SELECT p.*, t.title source_title, t.url source_url, t.summary source_summary FROM posts p
            JOIN trends t ON t.id=p.trend_id WHERE {where} ORDER BY p.created DESC, p.id DESC {limit}""")
    cards = "".join(post_card(
        p, db.query("SELECT * FROM publications WHERE post_id=?", (p["id"],)),
        next(iter(db.query("SELECT * FROM jobs WHERE post_id=? ORDER BY id DESC LIMIT 1", (p["id"],))), None)) for p in posts)
    options = lambda values, chosen: "".join(f'<option value="{k}"{" selected" if k == chosen else ""}>{v}</option>'
                                             for k, v in values)
    picker = ('<form method="get" action="/" class="filters">Status <select name="status" onchange="this.form.submit()">'
              f'{options(STATUS_FILTERS.items(), status)}</select> Show <select name="show" onchange="this.form.submit()">'
              f'{options(((v, v.title()) for v in LIMITS), show)}</select> '
              f"<small>{len(posts)} of {total}, newest first</small></form>")
    box = form("/remix", '<div class="panel"><h3>🔁 Remix a post you liked</h3>'
               '<input name="url" required placeholder="YouTube, Instagram or LinkedIn link">'
               '<textarea name="notes" rows="3" placeholder="Paste its caption or what is said (needed for most '
               'Instagram and LinkedIn links)"></textarea><p><label><input type="checkbox" name="short" value="1"> '
               'Short test version</label> <button>Make my version</button></p></div>')
    empty = '<div class="panel empty">Nothing here. Press <b>Generate now</b> to make new videos.</div>'
    return layout(stats() + box + f"<h2>Videos</h2>{picker}" + (cards or empty))


def trends_page(category=""):
    run = db.query("SELECT MAX(run) r FROM trends")[0]["r"]
    category = category if category in CFG["niches"] else ""
    where, args = ("niche=?", (run, category)) if category else ("top=1", (run,))
    rows = ""
    for t in db.query(f"SELECT * FROM trends WHERE run=? AND {where} ORDER BY score DESC", args):
        a = json.loads(t["analysis"] or "{}")
        detail = (f"{esc(a['angle'])}<br><small>Why: {esc(a['why_trending'])} · value {a['monetization_fit']}/10 · "
                  f"risk {a['risk']}/10</small>") if a else "<small>Analysed when you make the video</small>"
        rows += (f"<tr><td><span class='score'>{t['score']:.1f}</span></td><td>{link(t['url'], t['title']) or esc(t['title'])}<br>"
                 f"<small>{esc(t['niche'])} · {esc(t['source'])}</small></td><td>{detail}</td><td>"
                 + form("/make", "<button>Make video</button>", id=t["id"]) + "</td></tr>")
    options = "".join(f'<option value="{esc(k)}"{" selected" if k == category else ""}>{esc(label)}</option>'
                      for k, label in [("", "All categories (top 10)")] +
                      [(n, n.replace("_", " ").title()) for n in CFG["niches"]])
    picker = (f'<form method="get" action="/trends" style="display:inline">Category '
              f'<select name="category" onchange="this.form.submit()">{options}</select></form> '
              + form("/refresh-trends", "<button>Fetch latest topics</button>"))
    help_text = ("<p><small>Score = 2 × position in its source + 1.5 × freshness + 0.3 × keyword matches (max 6) "
                 "+ 1.5 for each extra source covering it + 0.5 for daily sources, then × how well that category "
                 "has performed for you (0.7 to 1.4). It measures how timely a topic is, not how viral it will be."
                 "</small></p>")
    empty = "" if rows else "<p>No topics here yet. Press <b>Fetch latest topics</b>, wait a minute, then refresh.</p>"
    return layout(f'<div class="panel">{picker}{help_text}</div>{empty}<div class="tablewrap"><table>'
                  f"<tr><th>Score</th><th>Topic</th><th>Analysis</th><th></th></tr>{rows}</table></div>",
                  "/trends", "Trending topics")


def schedule_page():
    rows = ""
    for x in db.query("""SELECT x.*, p.script, p.video FROM publications x JOIN posts p ON p.id=x.post_id
            ORDER BY x.due DESC LIMIT 100"""):
        actions = ""
        if x["status"] in ("pending", "failed"):
            actions = form("/cancel", '<button class="grey">Remove</button>', id=x["id"])
        if x["status"] == "failed":
            actions += " " + form("/retry", "<button>Retry</button>", id=x["id"])
        if x["status"] in ("pending", "failed"):
            actions += " " + form("/manual", '<input name="url" placeholder="link if you posted it yourself">'
                                  '<button class="grey">Posted manually</button>', id=x["id"])
        rows += (f"<tr><td>{when(x['due'])}</td><td>{esc(x['platform'])}</td>"
                 f"<td>{esc(json.loads(x['script'])['title'])} <a href='/video/{esc(x['video'])}'>video</a></td>"
                 f"<td><span class='chip {esc(x['status'])}'>{esc(x['status'])}</span> {link(x['url'], 'open')}<br><small>{esc(x['error'])}</small></td><td>{actions}</td></tr>")
    body = (f'<div class="tablewrap"><table><tr><th>When</th><th>Where</th><th>Video</th><th>Status</th><th></th></tr>{rows}</table></div>'
            if rows else '<div class="panel empty">Nothing scheduled yet. Approve a draft on the Review page.</div>')
    return layout(body, "/schedule", "Schedule")


def performance_page():
    rows = ""
    for r in db.query("""SELECT m.*, x.platform, x.url, p.script, p.niche, p.hook_style FROM metrics m
            JOIN publications x ON x.id=m.publication_id JOIN posts p ON p.id=x.post_id ORDER BY m.views DESC LIMIT 100"""):
        rows += (f"<tr><td>{esc(json.loads(r['script'])['title'])} {link(r['url'], 'open')}</td><td>{esc(r['platform'])}</td>"
                 f"<td>{r['views']}</td><td>{r['likes']}</td><td>{r['comments']}</td><td>{r['shares']}</td>"
                 f"<td>{r['saves']}</td><td>{r['watch_pct']:.0f}%</td><td>{esc(r['niche'])} / {esc(r['hook_style'])}</td></tr>")
    learned = "".join(f"<li>{label}: {esc(', '.join(f'{k} ×{v:.2f}' for k, v in learn.weights(key).items()) or 'not enough data yet')}</li>"
                      for label, key in (("Topic weight", "niche"), ("Hook style", "hook_style"), ("Posting hour (audience)", "hour")))
    return layout(f"""{stats()}<div class="panel">{form('/metrics', '<button>Refresh numbers</button>')}<h3>What the agent has learned</h3>
<ul>{learned}</ul></div><div class="tablewrap"><table><tr><th>Video</th><th>Where</th><th>Views</th><th>Likes</th><th>Comments</th><th>Shares</th>
<th>Saves</th><th>Watched</th><th>Topic / hook</th></tr>{rows}</table></div>""", "/performance", "Performance")


def background(fn, *args):
    def work():
        try:
            fn(*args)
            db.set_meta("last_error", "")
        except Exception as exc:
            pipeline.log.exception("background job failed")
            db.set_meta("last_error", str(exc)[:300])
    threading.Thread(target=work, daemon=True).start()


def make_one(trend_id):
    with pipeline.generating:
        trend = db.query("SELECT * FROM trends WHERE id=?", (trend_id,))[0]
        analysis = json.loads(trend["analysis"] or "null") or content.analyse(trend)
        pipeline.make_post(trend, analysis)


def voice_sample(name):
    path = DATA / "samples" / f"{name}-{voices.VOICES[name][2]}.mp3"
    if not path.exists():
        path.parent.mkdir(exist_ok=True)
        choice = {**voices.settings_for(name), "engine": "edge"}
        made, _ = media.speak(voices.SAMPLES[choice["language"]], path.with_suffix(""), choice)
        if made.suffix != ".mp3":  # offline fallback voice is not a sample of this one
            made.unlink()
            return None
    return path


def remake(post_id, data):
    """Apply the edits, then render with the current voice and look."""
    rows = db.query("SELECT script FROM posts WHERE id=? AND status IN ('script','draft')", (post_id,))
    if not rows:
        return
    script = json.loads(rows[0]["script"])
    with progress.job(f"Video: {script.get('title', post_id)}", post_id=post_id):
        apply_edits(script, data)
        db.execute("UPDATE posts SET script=? WHERE id=?", (json.dumps(script), post_id))  # keep edits if rendering fails
        progress.step(0, "Waiting for the current job to finish" if pipeline.generating.locked() else "Starting")
        with pipeline.generating:
            pipeline.build(post_id)


def save_recording(post_id, scene, name, data):
    ext = name.rsplit(".", 1)[-1].lower()
    if ext not in voices.AUDIO_TYPES or not 0 < scene <= 12 or not data:
        return False
    folder = voices.recording_dir(post_id)
    folder.mkdir(parents=True, exist_ok=True)
    for old in voices.AUDIO_TYPES:
        (folder / f"scene{scene}.{old}").unlink(missing_ok=True)
    (folder / f"scene{scene}.{ext}").write_bytes(data)
    return True


def make_remix(url, notes, short):
    with progress.job("Remix a post you liked"):
        progress.step(5, "Reading the link")
        with pipeline.generating:
            remix.remix(url, notes, short)


def act(path, data):
    """Handle a form post; returns the page to go back to."""
    one = lambda k: data.get(k, [""])[0].strip()
    item = int(one("id") or 0)
    if path == "/refresh-trends":
        background(trends.shortlist)
        return "/trends"
    if path == "/settings":
        return change(settings.save_settings, data, "/settings")
    if path == "/preset":
        return change(settings.apply_preset, one("preset"), "/settings")
    if path == "/sources":
        return change(settings.save_sources, data, "/sources")
    if path == "/sources/add":
        return change(settings.add_source, data, "/sources")
    if path == "/generate":
        background(pipeline.generate)
    elif path == "/remix":
        background(make_remix, one("url"), one("notes"), bool(one("short")))
    elif path == "/make":
        background(make_one, item)
    elif path == "/approve":
        rows = db.query("SELECT script FROM posts WHERE id=?", (item,))
        if rows and data.get("platform"):
            script = json.loads(rows[0]["script"])
            for key in ("title", "caption", "description"):
                stored = f"{key}_hi" if script.get("language") == "hi" else key
                script[stored] = one(key) or script.get(stored) or script[key]
            script["hashtags"] = content.fix_hashtags(one("hashtags").split())
            db.execute("UPDATE posts SET script=? WHERE id=? AND status='draft'", (json.dumps(script), item))
            due = int(datetime.fromisoformat(one("due")).timestamp()) if one("due") else None
            pipeline.approve(item, data.get("platform", []), due)
        return "/schedule"
    elif path == "/remake":
        background(remake, item, data)
    elif path == "/reject":
        db.execute("UPDATE posts SET status='rejected' WHERE id=? AND status IN ('script','draft')", (item,))
    elif path == "/cancel":
        db.execute("DELETE FROM publications WHERE id=? AND status IN ('pending','failed')", (item,))
        return "/schedule"
    elif path == "/retry":
        db.execute("UPDATE publications SET status='pending', error=NULL, due=? WHERE id=? AND status='failed'",
                   (int(time.time()), item))
        return "/schedule"
    elif path == "/manual":
        db.execute("UPDATE publications SET status='published', url=?, due=?, error=NULL WHERE id=? AND status IN ('pending','failed')",
                   (one("url"), int(time.time()), item))
        return "/schedule"
    elif path == "/metrics":
        background(pipeline.collect_metrics)
        return "/performance"
    return "/"


def settings_page():
    return layout(settings.settings_body(esc, form), "/settings", "Settings")


def sources_page():
    return layout(settings.sources_body(esc, form, link), "/sources", "Sources")


def change(fn, arg, page):
    try:
        fn(arg)
        db.set_meta("last_error", "")
    except ValueError as exc:
        db.set_meta("last_error", "Not saved. " + str(exc))
    return page


PAGES = {"/": review_page, "/trends": trends_page, "/schedule": schedule_page, "/performance": performance_page,
         "/sources": sources_page, "/settings": settings_page}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _allowed_host(self):
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _send(self, code, body=b"", ctype="text/html; charset=utf-8", extra=()):
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Content-Length", str(len(body))), ("X-Frame-Options", "DENY"), *extra):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        if not self._allowed_host():
            return self._send(403)
        path = self.path.split("?")[0]
        if path == "/status":
            return self._send(200, json.dumps(progress.snapshot()).encode(), "application/json")
        if path == "/":
            query = parse_qs(urlsplit(self.path).query)
            return self._send(200, review_page(query.get("show", ["5"])[0], query.get("status", ["review"])[0]).encode())
        if path == "/trends":
            category = parse_qs(urlsplit(self.path).query).get("category", [""])[0]
            return self._send(200, trends_page(category).encode())
        if path in PAGES:
            return self._send(200, PAGES[path]().encode())
        m = re.fullmatch(r"/sample/([\w-]+)\.mp3", path)
        if m and m[1] in voices.VOICES:
            sample = voice_sample(m[1])
            return self._send(200, sample.read_bytes(), "audio/mpeg") if sample else self._send(503)
        m = re.fullmatch(r"/cover/([\w.-]+\.png)", path)
        if m and (VIDEOS / m[1]).is_file():
            return self._send(200, (VIDEOS / m[1]).read_bytes(), "image/png")
        m = re.fullmatch(r"/video/([\w.-]+\.mp4)", path)
        if m and (VIDEOS / m[1]).is_file():
            return self._video(VIDEOS / m[1])
        self._send(404, b"not found")

    do_HEAD = do_GET

    def _video(self, path):
        """Byte ranges are needed for playback and seeking in Safari."""
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]):
            if m[1]:
                start, end = int(m[1]), min(int(m[2] or size - 1), size - 1)
            else:
                start = max(size - int(m[2]), 0)
            if start > end:
                return self._send(416, extra=[("Content-Range", f"bytes */{size}")])
            code = 206
        with open(path, "rb") as fh:
            fh.seek(start)
            body = fh.read(end - start + 1)
        extra = [("Accept-Ranges", "bytes")] + ([("Content-Range", f"bytes {start}-{end}/{size}")] if code == 206 else [])
        self._send(code, body, "video/mp4", extra)

    def do_POST(self):
        upload = re.fullmatch(r"/upload\?post=(\d+)&scene=(\d+)&name=([^&]+)", self.path)
        if upload:
            size = int(self.headers.get("Content-Length") or 0)
            if (not self._allowed_host() or size > 15_000_000
                    or not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN)):
                return self._send(403)
            ok = save_recording(int(upload[1]), int(upload[2]), upload[3], self.rfile.read(size))
            return self._send(200 if ok else 400)
        length = min(int(self.headers.get("Content-Length") or 0), 100_000)
        data = parse_qs(self.rfile.read(length).decode())
        if not self._allowed_host() or not secrets.compare_digest(data.get("token", [""])[0], TOKEN):
            return self._send(403, b"Page expired. Reload and try again.")
        target = act(self.path, data)
        self._send(303, extra=[("Location", target)])


def serve(port=None):
    port = port or CFG["general"]["port"]
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    pipeline.recover()
    threading.Thread(target=pipeline.scheduler_loop, daemon=True).start()
    print(f"Social Agent running at http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
