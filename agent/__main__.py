import argparse
import logging

from . import db

SAMPLE = {
    "title": "Your pipeline test video", "audio_mood": "calm", "hashtags": ["#AI", "#Money", "#Career"],
    "caption": "A test video.", "description": "A test video made locally.",
    "scenes": [
        {"voiceover": "This is a test of your local social agent.", "on_screen": "Test run", "visual_query": "laptop desk"},
        {"voiceover": "Voice, captions and on screen text are all made on your own computer.",
         "on_screen": "Made locally", "visual_query": "city skyline"},
        {"voiceover": "If you can see and hear this, video rendering works.", "on_screen": "It works",
         "visual_query": "happy person phone"},
    ],
}


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="agent")
    parser.add_argument("command", choices=["serve", "trends", "generate", "prototype", "test-video", "doctor", "publish-due",
                                            "metrics", "youtube-auth", "instagram-setup"])
    parser.add_argument("--count", type=int)
    args = parser.parse_args()
    db.init()
    from . import media, pipeline, publish, trends, web
    if args.command == "serve":
        web.serve()
    elif args.command == "trends":
        for i, t in enumerate(trends.shortlist(), 1):
            print(f"{i:2}. [{t['niche']}] {t['title']}  ({t['source']}, {t['score']})")
    elif args.command == "generate":
        print("Drafts created:", pipeline.generate(args.count))
    elif args.command == "prototype":
        print("Draft created:", pipeline.prototype())
    elif args.command == "test-video":
        path, seconds = media.render(SAMPLE, "test-video")
        print(f"Wrote {path} ({seconds:.1f}s)")
    elif args.command == "doctor":
        doctor()
    elif args.command == "publish-due":
        pipeline.publish_due()
    elif args.command == "metrics":
        pipeline.collect_metrics()
    elif args.command == "youtube-auth":
        publish.youtube_login()
    elif args.command == "instagram-setup":
        publish.instagram_setup()


def doctor():
    import requests
    from . import media, publish
    from .config import CFG, env
    def show(ok, text):
        print(("OK   " if ok else "TODO ") + text)
    try:
        show(True, f"ffmpeg: {media.ffmpeg()}")
    except Exception as exc:
        show(False, f"ffmpeg: {exc}")
    try:
        models = [m["name"] for m in requests.get(CFG["llm"]["url"] + "/api/tags", timeout=5).json()["models"]]
        model = CFG["llm"]["model"]
        show(model in models or f"{model}:latest" in models, f"Ollama running; model {model}")
    except Exception:
        show(False, "Ollama is not running (install from https://ollama.com/download and open it)")
    show(bool(env("PEXELS_API_KEY")), "Pexels key (optional: stock video backgrounds)")
    show(bool(env("YOUTUBE_API_KEY")), "YouTube API key (optional: trending Shorts)")
    show(publish.configured("youtube"), "YouTube publishing connected")
    show(publish.configured("instagram"), "Instagram publishing connected")


if __name__ == "__main__":
    main()
