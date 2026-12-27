"""The daily job, approval, scheduled publishing and statistics."""
import json
import logging
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import content, db, learn, media, progress, publish, trends, voices
from .config import CFG, DATA

log = logging.getLogger("pipeline")
generating = threading.Lock()


def build(post_id):
    """Render (or re-render) the video and cover for a written script."""
    rows = db.query("SELECT script, video FROM posts WHERE id=? AND status IN ('script','draft')", (post_id,))
    if not rows:
        return
    script, old = json.loads(rows[0]["script"]), rows[0]["video"]
    old_cover = script.get("cover")
    with progress.job(f"Video: {script.get('title', post_id)}", post_id=post_id):
        started = time.time()
        path, seconds = media.render(script, f"{datetime.now():%Y%m%d-%H%M%S}-{post_id}", post_id)
        script["seconds_video"] = round(time.time() - started)
        db.execute("UPDATE posts SET status='draft', video=?, duration=?, script=? WHERE id=?",
                   (path.name, seconds, json.dumps(script), post_id))
    for name in (old, old_cover):
        if name and name not in (path.name, script.get("cover")):
            (media.VIDEOS / name).unlink(missing_ok=True)


def make_post(trend, analysis, short=False, review=None):
    review = CFG["general"].get("review_scripts", True) if review is None else review
    with progress.job(f"{'Script' if review else 'Video'}: {trend['title'][:70]}"), progress.video():
        started = time.time()
        with progress.span(0, 100 if review else 40):
            progress.step(10, "Writing the script")
            style = learn.pick_hook(list(content.HOOK_STYLES))
            script, warnings = content.write_script(trend, analysis, style, short)
            if voices.settings_for(voices.current())["language"] == "hi":
                progress.step(70, "Translating into Hindi")
                voices.localise(script)  # so the Hindi can be checked before the video is made
                script["language"] = "hi"
        script["seconds_script"] = round(time.time() - started)
        post = db.insert("posts", trend_id=trend["id"], status="script", niche=trend["niche"], hook_style=style,
                         script=script, video="", duration=0, warnings=warnings)
        db.execute("UPDATE trends SET used=1 WHERE id=?", (trend["id"],))
        progress.attach(post)
        if not review:
            with progress.span(40, 100):
                build(post)
    log.info("draft %d ready: %s", post, script["title"])
    return post


def prototype():
    """One short draft from the top topic, to try the whole pipeline quickly."""
    topics = trends.shortlist()
    if not topics:
        raise RuntimeError("No topics found. Check your internet connection.")
    return make_post(topics[0], content.analyse(topics[0]), short=True, review=False)


def generate(count=None):
    """Find trends, analyse the top 10, produce drafts from the best ones."""
    if not generating.acquire(blocking=False):
        log.info("generation already running")
        return []
    try:
        count = count or CFG["general"]["posts_per_day"]
        with progress.job(f"Generate {count} video(s)", videos=count):
            return _generate(count)
    finally:
        generating.release()


def _generate(count):
        scored = []
        with progress.span(0, 10):
            shortlisted = trends.shortlist()
        for number, trend in enumerate(shortlisted):
            progress.step(10 + 40 * number / max(len(shortlisted), 1),
                          f"Analysing topic {number + 1} of {len(shortlisted)}")
            try:
                scored.append((content.analyse(trend), trend))
            except RuntimeError:
                raise
            except Exception as exc:
                log.warning("analysis failed for %r: %s", trend["title"], exc)
        scored.sort(key=lambda s: -s[0]["rank"])
        made = []
        # one post per niche first, then fill from whatever ranks highest
        ordered = sorted(range(len(scored)), key=lambda i: (scored[i][1]["niche"] in
                         {scored[j][1]["niche"] for j in range(i)}, i))
        for i in ordered:
            analysis, trend = scored[i]
            if len(made) >= count:
                break
            if analysis["risk"] >= 8:
                continue
            try:
                with progress.span(50 + 50 * len(made) / count, 50 + 50 * (len(made) + 1) / count):
                    made.append(make_post(trend, analysis))
            except Exception:
                log.exception("could not build a video for %r", trend["title"])
        return made


def next_slot(platform, now=None):
    """First free best-hour slot, at least 20 minutes away."""
    now = now or time.time()
    tz = ZoneInfo(CFG["general"]["audience_timezone"])
    taken = {int(r["due"]) for r in db.query(
        "SELECT due FROM publications WHERE platform=? AND status!='failed'", (platform,))}
    order = learn.hour_order(platform)
    per_day = min(CFG["general"]["posts_per_day"], len(order))
    start = datetime.fromtimestamp(now, tz)
    for day in range(30):
        date = (start + timedelta(days=day)).date()
        booked = sum(datetime.fromtimestamp(t, tz).date() == date for t in taken)
        if booked >= per_day:
            continue
        for hour in order:
            slot = int(datetime(date.year, date.month, date.day, hour, tzinfo=tz).timestamp())
            if slot > now + 1200 and slot not in taken:
                return slot
    return int(now + 86400)


def approve(post_id, platforms, due=None):
    _, changed = db.execute("UPDATE posts SET status='approved' WHERE id=? AND status IN ('draft','approved')", (post_id,))
    if not changed:
        return
    for platform in platforms:
        if platform not in ("youtube", "instagram"):
            continue
        db.execute("INSERT OR IGNORE INTO publications(post_id,platform,status,due) VALUES(?,?,'pending',?)",
                   (post_id, platform, due or next_slot(platform)))


def publish_due(now=None):
    now = now or time.time()
    db.execute("UPDATE publications SET status='published' WHERE status='scheduled' AND due<=?", (now,))
    # Never flush a backlog of stale trend videos (computer was off, or platform connected late).
    db.execute("""UPDATE publications SET status='failed', error='Missed its time by over a day. Retry to post now.'
        WHERE status='pending' AND due<?""", (now - 86400,))
    rows = db.query("""SELECT x.id, x.platform, x.due, p.script, p.video FROM publications x
        JOIN posts p ON p.id=x.post_id WHERE x.status='pending'""")
    for row in rows:
        # YouTube uploads right away and schedules on their side; Instagram waits until due.
        if not publish.configured(row["platform"]) or (row["platform"] == "instagram" and row["due"] > now):
            continue
        if not db.execute("UPDATE publications SET status='publishing' WHERE id=? AND status='pending'", (row["id"],))[1]:
            continue
        script = json.loads(row["script"])
        video = publish.video_path(row["video"])
        try:
            if row["platform"] == "youtube":
                remote, url = publish.youtube_upload(video, content.post_text(script, "title"), content.description(script),
                                                     script["hashtags"], row["due"],
                                                     publish.video_path(script["cover"]) if script.get("cover") else None)
                state = "scheduled" if row["due"] > time.time() + 300 else "published"
            else:
                remote, url = publish.instagram_upload(video, content.full_caption(script))
                state = "published"
            db.execute("UPDATE publications SET status=?, remote_id=?, url=?, error=NULL, due=? WHERE id=?",
                       (state, remote, url, max(row["due"], now) if state == "published" else row["due"], row["id"]))
            log.info("%s %s: %s", row["platform"], state, url)
        except Exception as exc:
            log.error("%s publish failed: %s", row["platform"], publish.redact(exc))
            db.execute("UPDATE publications SET status='failed', error=? WHERE id=?", (publish.redact(exc), row["id"]))


def collect_metrics():
    rows = db.query("""SELECT x.id, x.platform, x.remote_id, p.duration FROM publications x
        JOIN posts p ON p.id=x.post_id WHERE x.status='published' AND x.remote_id IS NOT NULL AND x.due>?""",
                    (time.time() - 45 * 86400,))
    for row in rows:
        if not publish.configured(row["platform"]):
            continue
        try:
            if row["platform"] == "youtube":
                s = publish.youtube_stats(row["remote_id"])
            else:
                s = publish.instagram_stats(row["remote_id"])
                s["watch_pct"] = 100 * s.pop("watch_ms") / 1000 / max(row["duration"], 1)
            if s:
                db.execute("INSERT OR REPLACE INTO metrics VALUES(?,?,?,?,?,?,?,?)", (
                    row["id"], time.time(), s["views"], s["likes"], s["comments"], s["shares"], s["saves"], s["watch_pct"]))
        except Exception as exc:
            log.warning("metrics failed for %s %s: %s", row["platform"], row["remote_id"], publish.redact(exc))


def cleanup():
    """Delete videos of rejected posts and of anything older than 30 days."""
    db.execute("DELETE FROM events WHERE ts<?", (time.time() - 14 * 86400,))
    for row in db.query("""SELECT video FROM posts WHERE created<? AND id NOT IN
            (SELECT post_id FROM publications WHERE status IN ('pending','publishing'))""", (time.time() - 30 * 86400,)):
        if row["video"]:
            (DATA / "videos" / row["video"]).unlink(missing_ok=True)
            (DATA / "videos" / row["video"].replace(".mp4", "-cover.png")).unlink(missing_ok=True)


def recover():
    """An upload cut off mid-way may or may not have gone out, so never retry it automatically."""
    progress.interrupted()
    db.execute("""UPDATE publications SET status='failed',
        error='Interrupted during upload. Check the channel before retrying.' WHERE status='publishing'""")


def tick(now=None):
    now = now or time.time()
    today = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
    if (datetime.fromtimestamp(now).strftime("%H:%M") >= CFG["general"]["generate_at"]
            and db.get_meta("generated_on") != today and not generating.locked()):
        attempts_key = f"attempts_{today}"
        attempts = int(db.get_meta(attempts_key, 0))
        if attempts < 3 and now - float(db.get_meta("last_attempt", 0)) > 1800:
            db.set_meta(attempts_key, attempts + 1)
            db.set_meta("last_attempt", now)
            threading.Thread(target=_daily, args=(today,), daemon=True).start()
    publish_due(now)
    if now - float(db.get_meta("metrics_at", 0)) > 6 * 3600:
        db.set_meta("metrics_at", now)
        collect_metrics()
        cleanup()


def _daily(today):
    try:
        if generate():
            db.set_meta("generated_on", today)
            db.set_meta("last_error", "")
        else:
            db.set_meta("last_error", "No drafts were produced. See the log in the terminal.")
    except Exception as exc:
        log.exception("daily generation failed")
        db.set_meta("last_error", str(exc)[:300])


def scheduler_loop():
    while True:
        try:
            tick()
        except Exception:
            log.exception("scheduler error")
        time.sleep(60)
