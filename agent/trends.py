"""Collect trending topics from free sources and shortlist the best 10."""
import html
import json
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from datetime import datetime
from urllib.parse import quote_plus

import requests

from . import db, learn, net, progress
from .config import CFG, env

log = logging.getLogger("trends")
_news_lock, _news_at = threading.Lock(), 0.0
UA = {"User-Agent": "social-agent/1.0 (personal local app)"}
STOP = set("the a an and or of to in on for with is are was be by at from as it its this that how why what "
           "new will your you after over says can could".split())


def _get(url, **kw):
    r = requests.get(url, headers=kw.pop("headers", UA), timeout=20, **kw)
    r.raise_for_status()
    return r


def clean(text, limit=600):
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _when(text):
    if not text:
        return None
    for parse in (parsedate_to_datetime, lambda t: datetime.fromisoformat(t.replace("Z", "+00:00"))):
        try:
            return parse(text).timestamp()
        except (ValueError, TypeError):
            pass
    return None


def parse_feed(xml_bytes, source, limit=25):
    """RSS 2.0 and Atom."""
    root = ET.fromstring(xml_bytes)
    nodes = [n for n in root.iter() if n.tag.split("}")[-1] in ("item", "entry")]
    items = []
    for rank, node in enumerate(nodes[:limit]):
        f = {}
        for child in node:
            tag = child.tag.split("}")[-1]
            if tag == "link":
                f.setdefault("link", child.get("href") or (child.text or "").strip())
            elif tag == "news_item":  # Google Trends puts headlines here
                for sub in child:
                    if sub.tag.split("}")[-1] == "news_item_title":
                        f["description"] = f.get("description", "") + " " + (sub.text or "")
                        f.setdefault("news_title", sub.text or "")
                    elif sub.tag.split("}")[-1] == "news_item_url":
                        f.setdefault("news_url", sub.text or "")
            else:
                f.setdefault(tag, child.text or "")
        # a Google Trends title is just the search words; its first headline says what happened
        title = clean(f.get("news_title") or f.get("title"), 200)
        if title:
            items.append({
                "title": title,
                "url": f.get("news_url") or f.get("link", ""),
                "summary": clean(f.get("description") or f.get("summary") or f.get("content")),
                "source": source,
                "published": _when(f.get("pubDate") or f.get("published") or f.get("updated")),
                "popularity": 1 - rank / max(limit, 1),
            })
    return items


def google_trends():
    return parse_feed(_get(f"https://trends.google.com/trending/rss?geo={CFG['sources']['geo']}").content, "google_trends")


def _google_news(search, days):
    global _news_at
    geo = CFG["sources"]["geo"]
    url = f"https://news.google.com/rss/search?q={quote_plus(search)}+when:{days}d&hl=en-{geo}&gl={geo}&ceid={geo}:en"
    with _news_lock:  # Google News throttles bursts, so send these one at a time
        time.sleep(max(0.0, _news_at + 1.5 - time.monotonic()))
        try:
            response = _get(url)
        finally:
            _news_at = time.monotonic()
    items = parse_feed(response.content, "google_news", 15)
    for item in items:  # Google appends " - Publisher" to each headline
        item["title"] = item["title"].rsplit(" - ", 1)[0]
    return items


def _bing_news(search):
    response = _get("https://www.bing.com/news/search",
                    params={"q": search, "format": "rss", "cc": CFG["sources"]["geo"]})
    return parse_feed(response.content, "bing_news", 15)


def news(search, days=1):
    """Google News, or Bing News when Google refuses or fails."""
    found = net.first_that_works([("Google News", lambda: _google_news(search, days)),
                                  ("Bing News", lambda: _bing_news(search))]) or []
    return [i for i in found if not re.search(r"\bPage \d+\b", i["title"])]  # site index pages


def reddit(subs):
    """One combined request: Reddit rate-limits anonymous RSS hard."""
    return parse_feed(_get(f"https://www.reddit.com/r/{'+'.join(subs)}/top/.rss?t=day").content, "reddit", 25)


def hacker_news():
    hits = _get("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=30").json()["hits"]
    return [{"title": h["title"], "url": h.get("url") or f"https://news.ycombinator.com/item?id={h['objectID']}",
             "summary": "", "source": "hacker_news", "published": h.get("created_at_i"),
             "popularity": min(1.0, (h.get("points") or 0) / 400)} for h in hits if h.get("title")]


def youtube_trending():
    """Most-viewed recent Shorts-length videos per niche. Needs a free API key."""
    key = env("YOUTUBE_API_KEY")
    if not key:
        return []
    items = []
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * 86400))
    for niche, words in CFG["niches"].items():
        data = _get("https://www.googleapis.com/youtube/v3/search", headers={**UA, "X-Goog-Api-Key": key}, params={
            "part": "snippet", "type": "video", "order": "viewCount", "videoDuration": "short",
            "publishedAfter": since, "q": " | ".join(words[:4]), "relevanceLanguage": "en",
            "regionCode": CFG["sources"]["geo"], "maxResults": 10}).json()
        for rank, v in enumerate(data.get("items", [])):
            s = v["snippet"]
            items.append({"title": clean(s["title"], 200), "url": f"https://youtube.com/shorts/{v['id']['videoId']}",
                          "summary": clean(s.get("description")), "source": "youtube",
                          "published": _when(s.get("publishedAt")), "popularity": 1 - rank / 10})
    return items


def instagram_hashtags():
    """Top media for hashtags via Meta's official Hashtag Search API."""
    token, user = env("IG_ACCESS_TOKEN"), env("IG_USER_ID")
    if not (token and user):
        return []
    base, auth = "https://graph.facebook.com/v27.0", {**UA, "Authorization": f"Bearer {token}"}
    items = []
    for tag in CFG["sources"].get("instagram_hashtags", []):
        found = _get(f"{base}/ig_hashtag_search", headers=auth, params={"user_id": user, "q": tag}).json()["data"]
        if not found:
            continue
        media = _get(f"{base}/{found[0]['id']}/top_media", headers=auth, params={
            "user_id": user, "fields": "caption,permalink,like_count,comments_count"}).json().get("data", [])
        for rank, m in enumerate(media[:10]):
            if m.get("caption"):
                items.append({"title": clean(m["caption"].split("\n")[0], 200), "url": m.get("permalink", ""),
                              "summary": clean(m["caption"]), "source": "instagram",
                              "published": None, "popularity": 1 - rank / 10})
    return items


def site_search(source):
    return "site:" + source["url"].split("://", 1)[-1].removeprefix("www.").rstrip("/")


def fetch(source):
    """Items for one entry of the Sources page."""
    method = source["method"]
    if method == "trends":
        return google_trends()
    if method == "reddit":
        return reddit(CFG["sources"]["subreddits"]) if CFG["sources"]["subreddits"] else []
    if method == "hackernews":
        return hacker_news()
    if method == "youtube":
        return youtube_trending()
    if method == "rss":
        return parse_feed(_get(source["feed"] or source["url"]).content, source["name"])
    if method == "news":
        return news(site_search(source), days=3)
    return []


def collect():
    jobs = [s for s in CFG["catalog"] if s["enabled"] and s["method"] != "link"]
    status = {}

    def run_job(source):
        backup = False
        try:
            try:
                found = fetch(source)
            except requests.HTTPError as exc:  # the site refused or is down: get its stories from news search
                if source["method"] in ("news", "youtube"):
                    raise
                # news search has no pages for these two sites, so ask for the subjects instead
                query = ("India AI technology personal finance careers" if source["method"] in ("trends", "reddit")
                         else site_search(source))
                found, backup = news(query, days=3), True
                if not found:
                    raise exc
        except Exception as exc:  # one broken source must not stop the run
            log.warning("source %s failed: %s", source["name"], str(exc)[:160])
            status[source["name"]] = ("Reddit refused the request (it often blocks apps)" if source["method"] == "reddit"
                                      else "failed: " + str(exc)[:80])
            return []
        recent = [i for i in found if not i["published"] or time.time() - i["published"] < 3 * 86400]
        status[source["name"]] = ("needs a YouTube API key" if source["method"] == "youtube" and not env("YOUTUBE_API_KEY")
                                  else f"{len(recent)} recent items" + (" (via news search: the site refused)" if backup else ""))
        for item in found:
            item["source"] = source["name"]
            item["boost"] = 0.5 if source["daily"] else 0
        return found

    with ThreadPoolExecutor(8) as pool:
        items = [item for found in pool.map(run_job, jobs) for item in found]
    for search in CFG["sources"]["news_searches"]:
        try:
            items += news(search)
        except Exception as exc:
            log.warning("news search failed: %s", str(exc)[:160])
    try:
        items += instagram_hashtags()
    except Exception as exc:
        log.warning("instagram hashtags failed: %s", str(exc)[:160])
    db.set_meta("source_status", json.dumps(status))
    return items


def tokens(title):
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if len(w) > 2 and w not in STOP}


def similar(a, b):
    return bool(a and b) and len(a & b) / min(len(a), len(b)) >= 0.5


def niche_of(item):
    title, summary = item["title"].lower(), item["summary"].lower()
    best, best_hits = None, 0
    for niche, words in CFG["niches"].items():
        hits = sum((2 if re.search(rf"\b{re.escape(w)}\b", title) else 0) +
                   (1 if re.search(rf"\b{re.escape(w)}\b", summary) else 0) for w in words)
        if hits > best_hits:
            best, best_hits = niche, hits
    return (best, best_hits) if best_hits >= 2 else (None, 0)


def rank(items, weights=None, used_titles=(), now=None, top=10, per_niche=4):
    now = now or time.time()
    weights = weights or {}
    used = [tokens(t) for t in used_titles]
    clusters = []
    for item in items:
        t = tokens(item["title"])
        niche, hits = niche_of(item)
        if not niche or any(similar(t, u) for u in used):
            continue
        if item["published"] and now - item["published"] > 3 * 86400:
            continue
        cluster = next((c for c in clusters if similar(t, c["tokens"])), None)
        if cluster:
            cluster["sources"].add(item["source"])
            if len(item["summary"]) > len(cluster["item"]["summary"]):
                cluster["item"] = item
            continue
        clusters.append({"item": item, "tokens": t, "sources": {item["source"]}, "niche": niche, "hits": hits})
    for c in clusters:
        item = c["item"]
        age_h = (now - item["published"]) / 3600 if item["published"] else 24
        freshness = max(0.0, 1 - age_h / 72)
        score = 2 * item["popularity"] + 1.5 * freshness + 0.3 * min(c["hits"], 6) + 1.5 * (len(c["sources"]) - 1) + item.get("boost", 0)
        c["score"] = round(score * weights.get(c["niche"], 1.0), 3)
    picked, counts = [], {}
    for c in sorted(clusters, key=lambda c: -c["score"]):
        if counts.get(c["niche"], 0) < per_niche:
            counts[c["niche"]] = counts.get(c["niche"], 0) + 1
            picked.append({**c["item"], "niche": c["niche"], "score": c["score"]})
        if len(picked) == top:
            break
    return picked


def top_picks(ranked, top=10, per_niche=4):
    """The overall shortlist: best first, without letting one category take over."""
    picked, counts = [], {}
    for item in ranked:
        counts[item["niche"]] = counts.get(item["niche"], 0) + 1
        if counts[item["niche"]] <= per_niche and len(picked) < top:
            picked.append(item)
    return picked


def shortlist():
    """Store up to 10 topics per category and return the overall top 10."""
    progress.step(5, "Collecting trending topics from your sources")
    used = [r["title"] for r in db.query("SELECT title FROM trends WHERE used=1 AND created>?", (time.time() - 14 * 86400,))]
    ranked = rank(collect(), learn.weights("niche"), used, top=1000, per_niche=10)
    picked = top_picks(ranked)
    run = int(time.time())
    for p in ranked:
        p["id"] = db.insert("trends", run=run, title=p["title"], url=p["url"], source=p["source"],
                            summary=p["summary"], niche=p["niche"], score=p["score"], top=int(p in picked))
    log.info("shortlisted %d topics (%d across all categories)", len(picked), len(ranked))
    return picked
