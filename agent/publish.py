"""Official YouTube Data API and Instagram Graph API publishing and statistics."""
import logging
import re
import time
from datetime import datetime, timezone

import requests

from .config import DATA, VIDEOS, env

log = logging.getLogger("publish")
GRAPH = "https://graph.facebook.com/v27.0"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload/v27.0"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]
TOKEN_FILE = DATA / "youtube_token.json"
CLIENT_FILE = DATA / "client_secret.json"


def redact(text):
    return re.sub(r"(access_token=|OAuth |Bearer |client_secret=|fb_exchange_token=)[^&\s\"']+", r"\1***", str(text))[:500]


def configured(platform):
    if platform == "youtube":
        return TOKEN_FILE.exists()
    return bool(env("IG_USER_ID") and env("IG_ACCESS_TOKEN"))


# ---------- YouTube ----------
def youtube_login():
    from google_auth_oauthlib.flow import InstalledAppFlow
    if not CLIENT_FILE.exists():
        raise SystemExit(f"Put your OAuth 'Desktop app' client file at {CLIENT_FILE} (see README).")
    creds = InstalledAppFlow.from_client_secrets_file(CLIENT_FILE, SCOPES).run_local_server(port=0)
    TOKEN_FILE.write_text(creds.to_json())
    TOKEN_FILE.chmod(0o600)
    print("YouTube connected.")


def _youtube(api="youtube", version="v3"):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not creds.valid:
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json())
    return build(api, version, credentials=creds, cache_discovery=False)


def youtube_upload(video, title, desc, tags, publish_at, cover=None):
    """Upload now; YouTube itself makes it public at publish_at (computer may be off)."""
    from googleapiclient.http import MediaFileUpload
    status = {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    if publish_at > time.time() + 300:
        status["privacyStatus"] = "private"
        status["publishAt"] = datetime.fromtimestamp(publish_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    body = {"snippet": {"title": title[:100], "description": desc[:4900], "categoryId": "28",
                        "tags": [t.lstrip("#") for t in tags]}, "status": status}
    request = _youtube().videos().insert(part="snippet,status", body=body,
                                         media_body=MediaFileUpload(str(video), mimetype="video/mp4", resumable=True))
    response = None
    while response is None:
        _, response = request.next_chunk(num_retries=3)
    if cover and cover.is_file():
        try:  # needs a verified channel; the video's first frame is the cover anyway
            _youtube().thumbnails().set(videoId=response["id"],
                                        media_body=MediaFileUpload(str(cover), mimetype="image/png")).execute()
        except Exception as exc:
            log.info("thumbnail not set: %s", redact(exc))
    return response["id"], f"https://youtube.com/shorts/{response['id']}"


def youtube_stats(video_id):
    items = _youtube().videos().list(part="statistics", id=video_id).execute().get("items")
    if not items:
        return None
    s = items[0]["statistics"]
    out = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
           "comments": int(s.get("commentCount", 0)), "shares": 0, "saves": 0, "watch_pct": 0.0}
    try:  # Analytics lags 2-3 days
        report = _youtube("youtubeAnalytics", "v2").reports().query(
            ids="channel==MINE", startDate="2020-01-01", endDate=datetime.now().strftime("%Y-%m-%d"),
            metrics="shares,averageViewPercentage", filters=f"video=={video_id}").execute()
        if report.get("rows"):
            out["shares"], out["watch_pct"] = int(report["rows"][0][0]), float(report["rows"][0][1])
    except Exception as exc:
        log.info("youtube analytics not ready: %s", redact(exc))
    return out


# ---------- Instagram ----------
def _graph(method, url, **kw):
    headers = {"Authorization": f"OAuth {env('IG_ACCESS_TOKEN')}", **kw.pop("headers", {})}
    r = requests.request(method, url, headers=headers, timeout=kw.pop("timeout", 60), **kw)
    if not r.ok:
        raise RuntimeError(f"Instagram API {r.status_code}: {redact(r.text)}")
    return r.json()


def instagram_upload(video, caption):
    user = env("IG_USER_ID")
    container = _graph("POST", f"{GRAPH}/{user}/media", data={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200],
        "share_to_feed": "true", "is_ai_generated": "true"})["id"]
    data = video.read_bytes()
    _graph("POST", f"{RUPLOAD}/{container}", data=data, timeout=600,
           headers={"offset": "0", "file_size": str(len(data))})
    for _ in range(60):
        state = _graph("GET", f"{GRAPH}/{container}", params={"fields": "status_code,status"})
        if state.get("status_code") == "FINISHED":
            break
        if state.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram rejected the video: {state.get('status')}")
        time.sleep(10)
    else:
        raise RuntimeError("Instagram processing timed out")
    media = _graph("POST", f"{GRAPH}/{user}/media_publish", data={"creation_id": container})["id"]
    try:
        url = _graph("GET", f"{GRAPH}/{media}", params={"fields": "permalink"}).get("permalink", "")
    except Exception:
        url = ""
    return media, url


def instagram_stats(media_id):
    data = _graph("GET", f"{GRAPH}/{media_id}/insights", params={
        "metric": "views,likes,comments,shares,saved,ig_reels_avg_watch_time"})["data"]
    v = {d["name"]: d["values"][0]["value"] for d in data}
    return {"views": v.get("views", 0), "likes": v.get("likes", 0), "comments": v.get("comments", 0),
            "shares": v.get("shares", 0), "saves": v.get("saved", 0),
            "watch_ms": v.get("ig_reels_avg_watch_time", 0)}


def instagram_setup():
    """Exchange a short-lived token for a long-lived Page token and save it to .env."""
    from getpass import getpass
    from .config import set_env
    app_id = input("Meta App ID: ").strip()
    secret = getpass("Meta App Secret (hidden): ").strip()
    short = getpass("User token from Graph API Explorer (hidden): ").strip()
    r = requests.get(f"{GRAPH}/oauth/access_token", timeout=30, params={
        "grant_type": "fb_exchange_token", "client_id": app_id, "client_secret": secret, "fb_exchange_token": short})
    if not r.ok:
        raise SystemExit("Token exchange failed: " + redact(r.text))
    long_lived = r.json()["access_token"]
    pages = requests.get(f"{GRAPH}/me/accounts", timeout=30, headers={"Authorization": f"Bearer {long_lived}"},
                         params={"fields": "name,access_token,instagram_business_account{id,username}"}).json()
    pages = [p for p in pages.get("data", []) if p.get("instagram_business_account")]
    if not pages:
        raise SystemExit("No Facebook Page with a linked Instagram Business/Creator account found.")
    for i, p in enumerate(pages):
        print(f"{i}: {p['name']} -> @{p['instagram_business_account'].get('username')}")
    page = pages[int(input("Number: ") or 0)] if len(pages) > 1 else pages[0]
    set_env({"IG_USER_ID": page["instagram_business_account"]["id"], "IG_ACCESS_TOKEN": page["access_token"]})
    print("Instagram connected. Restart the server.")


def video_path(name):
    return VIDEOS / name
