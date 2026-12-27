import json
import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("SOCIAL_AGENT_DATA", ROOT / "data"))
VIDEOS = DATA / "videos"
MUSIC = ROOT / "assets" / "music"
ENV_FILE = ROOT / ".env"


def _load_env():
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def env(key):
    return os.environ.get(key, "").strip()


def set_env(values):
    """Update keys in .env, readable by the owner only."""
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    lines = [l for l in lines if l.split("=", 1)[0].strip() not in values]
    lines += [f"{k}={v}" for k, v in values.items()]
    ENV_FILE.write_text("\n".join(lines) + "\n")
    ENV_FILE.chmod(0o600)
    os.environ.update(values)


_load_env()
VIDEOS.mkdir(parents=True, exist_ok=True)
SETTINGS_FILE = DATA / "settings.json"


def load():
    """config.toml and sources.json are the defaults; choices made on the dashboard override them."""
    with open(ROOT / "config.toml", "rb") as fh:
        cfg = tomllib.load(fh)
    cfg["catalog"] = json.loads((ROOT / "sources.json").read_text())
    if SETTINGS_FILE.exists():
        for section, value in json.loads(SETTINGS_FILE.read_text()).items():
            if section == "catalog":
                cfg["catalog"] = value
            else:
                cfg.setdefault(section, {}).update(value)
    return cfg


def save(section, value):
    saved = json.loads(SETTINGS_FILE.read_text()) if SETTINGS_FILE.exists() else {}
    if section == "catalog":
        saved["catalog"] = value
    else:
        saved.setdefault(section, {}).update(value)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(saved, indent=1))
    tmp.replace(SETTINGS_FILE)
    fresh = load()
    CFG.clear()
    CFG.update(fresh)


CFG = load()
