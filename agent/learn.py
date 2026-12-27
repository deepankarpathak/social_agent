"""Turn past performance into weights for topics, hooks and posting hours."""
import json
import math
import random
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import db
from .config import CFG

MIN_AGE = 48 * 3600  # compare posts only once they have had two days to gather views


def score(m):
    views = max(m["views"] or 0, 0)
    engaged = (m["likes"] or 0) + 2 * (m["comments"] or 0) + 3 * (m["shares"] or 0) + 3 * (m["saves"] or 0)
    return math.log1p(views) + 10 * min(engaged / max(views, 1), 0.5) + 2 * min((m["watch_pct"] or 0) / 100, 1.5)


def history(now=None):
    now = now or time.time()
    rows = db.query("""SELECT m.*, x.platform, x.due, p.niche, p.hook_style, p.script FROM metrics m
        JOIN publications x ON x.id=m.publication_id JOIN posts p ON p.id=x.post_id
        WHERE x.due < ?""", (now - MIN_AGE,))
    tz = ZoneInfo(CFG["general"]["audience_timezone"])
    by_platform = {}
    for r in rows:
        r["raw"] = score(r)
        r["hour"] = datetime.fromtimestamp(r["due"], tz).hour
        by_platform.setdefault(r["platform"], []).append(r["raw"])
    for r in rows:  # 1.0 = average for that platform
        mean = sum(by_platform[r["platform"]]) / len(by_platform[r["platform"]])
        r["score"] = r["raw"] / mean if mean else 1.0
    return rows


def _averages(rows, key, prior=3):
    """Mean score per value, pulled toward 1.0 while there is little data."""
    groups = {}
    for r in rows:
        groups.setdefault(r[key], []).append(r["score"])
    return {k: (sum(v) + prior) / (len(v) + prior) for k, v in groups.items()}


def weights(key):
    return {k: max(0.7, min(1.4, v)) for k, v in _averages(history(), key).items()}


def pick_hook(styles, explore=0.25):
    avg = _averages(history(), "hook_style")
    used = [r["hook_style"] for r in db.query("SELECT hook_style FROM posts ORDER BY id DESC LIMIT ?", (len(styles) - 1,))]
    unused = [s for s in styles if s not in avg and s not in used]
    if unused:
        return random.choice(unused)
    if not avg or random.random() < explore:
        return random.choice(list(styles))
    return max(styles, key=lambda s: avg.get(s, 1.0))


def hour_order(platform, hours=None, explore=0.2):
    """Posting hours, best first. Untested hours get an optimistic score so they are tried."""
    hours = hours or CFG["general"]["posting_hours"]
    avg = _averages([r for r in history() if r["platform"] == platform], "hour")
    ordered = sorted(hours, key=lambda h: -avg.get(h, 1.05))
    if random.random() < explore:
        random.shuffle(ordered)
    return ordered


def prompt_hints():
    rows = sorted(history(), key=lambda r: r["score"])
    if len(rows) < 6:
        return ""
    hook = lambda r: json.loads(r["script"])["scenes"][0]["voiceover"][:100]
    return ("Past hooks that performed WELL (learn the style, do not copy): "
            + " | ".join(hook(r) for r in rows[-3:])
            + "\nPast hooks that performed POORLY (avoid this style): "
            + " | ".join(hook(r) for r in rows[:3]))
