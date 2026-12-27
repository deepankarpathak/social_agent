"""What the agent is doing right now, how far along it is, and how long it took."""
import threading
import time
from contextlib import contextmanager

from . import db

_local = threading.local()


class Job:
    def __init__(self, job_id, label):
        self.id, self.label, self.low, self.high, self.message = job_id, label, 0.0, 100.0, ""
        self.video = None  # (low, high) of the video being made now


def current():
    return getattr(_local, "job", None)


def log(message, job_id=None):
    db.execute("INSERT INTO events(ts,job_id,message) VALUES(?,?,?)", (time.time(), job_id, message[:300]))


@contextmanager
def job(label, videos=1, post_id=None):
    """Track one piece of work. A job started inside another one joins it."""
    outer = current()
    if outer:
        attach(post_id)
        yield outer
        return
    job_id = db.execute("INSERT INTO jobs(label,videos,post_id,state,step,percent,item,started) VALUES(?,?,?,'running','Starting',0,0,?)",
                        (label, videos, post_id, time.time()))[0]
    _local.job = this = Job(job_id, label)
    log(f"Started: {label}", job_id)
    try:
        yield this
    except BaseException as exc:
        _end(job_id, "failed", str(exc)[:300])
        log(f"Failed: {label} ({str(exc)[:200]})", job_id)
        raise
    else:
        _end(job_id, "done", None)
        took = db.query("SELECT finished-started s FROM jobs WHERE id=?", (job_id,))[0]["s"]
        log(f"Finished: {label} in {duration(took)}", job_id)
    finally:
        _local.job = None


def _end(job_id, state, error):
    db.execute("UPDATE jobs SET state=?, error=?, finished=?, percent=CASE WHEN ?='done' THEN 100 ELSE percent END WHERE id=?",
               (state, error, time.time(), state, job_id))


def attach(post_id):
    this = current()
    if this and post_id is not None:
        db.execute("UPDATE jobs SET post_id=? WHERE id=?", (post_id, this.id))


def step(percent, message):
    """percent is 0-100 within the current span. Does nothing outside a job."""
    this = current()
    if not this:
        return
    overall = this.low + (this.high - this.low) * max(0, min(percent, 100)) / 100
    low, high = this.video or (0.0, 100.0)
    item = round(100 * max(0.0, min((overall - low) / (high - low), 1.0)))
    db.execute("UPDATE jobs SET percent=MAX(percent,?), item=MAX(item,?), step=? WHERE id=?",
               (round(overall), item, message, this.id))
    if message != this.message:
        this.message = message
        log(message, this.id)


@contextmanager
def span(low, high):
    """Map the steps inside onto low..high of the surrounding work."""
    this = current()
    if not this:
        yield
        return
    old = this.low, this.high
    width = old[1] - old[0]
    this.low, this.high = old[0] + width * low / 100, old[0] + width * high / 100
    try:
        yield
    finally:
        this.low, this.high = old


@contextmanager
def video():
    """Steps inside count towards one video, so its own percentage can be shown within a batch."""
    this = current()
    if not this or this.video:
        yield
        return
    this.video = this.low, this.high
    db.execute("UPDATE jobs SET item=0, post_id=CASE WHEN videos>1 THEN NULL ELSE post_id END WHERE id=?", (this.id,))
    try:
        yield
    finally:
        this.video = None


def duration(seconds):
    seconds = int(round(seconds or 0))
    return f"{seconds // 60}m {seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


def interrupted():
    """Anything still 'running' when the server starts was cut off."""
    db.execute("UPDATE jobs SET state='failed', error='Interrupted when the agent stopped', finished=? WHERE state='running'",
               (time.time(),))


def snapshot():
    now = time.time()
    active = db.query("SELECT * FROM jobs WHERE state='running' ORDER BY id")
    videos = sum(j["videos"] for j in active)
    percent = round(sum(j["percent"] * j["videos"] for j in active) / videos) if videos else 0
    return {
        "busy": bool(active), "videos": videos, "percent": percent,
        "jobs": [{"post_id": j["post_id"], "label": j["label"], "percent": j["percent"], "item": j["item"], "step": j["step"],
                  "started": j["started"], "elapsed": duration(now - j["started"])} for j in active],
        "events": [{"time": time.strftime("%H:%M:%S", time.localtime(e["ts"])), "message": e["message"]}
                   for e in db.query("SELECT ts, message FROM events ORDER BY id DESC LIMIT 25")],
        "recent": [{"label": j["label"], "state": j["state"], "took": duration(j["finished"] - j["started"]),
                    "from": time.strftime("%H:%M", time.localtime(j["started"])),
                    "to": time.strftime("%H:%M", time.localtime(j["finished"]))}
                   for j in db.query("SELECT * FROM jobs WHERE state!='running' ORDER BY id DESC LIMIT 6")],
    }
