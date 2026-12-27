"""Make an original video inspired by a post you liked. Never downloads or reuses the other video."""
import re
import time
from html.parser import HTMLParser
from urllib.parse import urlparse

import requests

from . import content, db, pipeline, trends

SITES = ("youtube.com", "youtu.be", "instagram.com", "linkedin.com")
MIN_TEXT = 80


def site_of(url):
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    if parts.scheme in ("http", "https"):
        return next((s for s in SITES if host == s or host.endswith("." + s)), None)
    return None


class _Meta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and a.get("property") in ("og:title", "og:description") and a.get("content"):
            self.found[a["property"]] = a["content"]


def public_text(url):
    """Whatever the page shows without logging in. Often nothing for Instagram and LinkedIn."""
    headers = {"User-Agent": "social-agent/1.0"}
    found = []
    try:
        if site_of(url) in ("youtube.com", "youtu.be"):
            r = requests.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"},
                             headers=headers, timeout=15)
            r.raise_for_status()
            found.append(r.json().get("title", ""))
        r = requests.get(url, headers=headers, timeout=15)
        r.raise_for_status()
        if site_of(r.url):  # ignore redirects that leave the supported sites
            parser = _Meta()
            parser.feed(r.text[:600_000])
            found += parser.found.values()
    except (requests.RequestException, ValueError):
        pass
    generic = ("log in", "sign up", "login", "sign in", "enjoy the videos and music you love")
    texts = [trends.clean(t, 1500) for t in found]
    return "\n".join(dict.fromkeys(t for t in texts if t and not any(g in t.lower() for g in generic)))


def remix(url, notes="", short=False):
    url, notes = url.strip(), notes.strip()
    if not site_of(url):
        raise RuntimeError("Paste a YouTube, Instagram or LinkedIn link.")
    reference = trends.clean("\n".join(t for t in (notes, public_text(url)) if t), 2500)
    if len(reference) < MIN_TEXT:
        raise RuntimeError("Could not read enough from that link. Paste its caption, or what is said in the video, "
                           "into the text box and try again.")
    title = trends.clean(reference, 90)
    niche = trends.niche_of({"title": reference[:200], "summary": reference})[0] or "tech_future"
    trend_id = db.insert("trends", run=0, title=title, url=url, source="remix", summary=reference,
                         niche=niche, score=1.0)
    trend = db.query("SELECT * FROM trends WHERE id=?", (trend_id,))[0]
    return pipeline.make_post(trend, content.analyse(trend), short=short)
