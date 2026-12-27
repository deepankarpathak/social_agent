import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ["SOCIAL_AGENT_DATA"] = tempfile.mkdtemp()

from agent import config, net, progress, settings_pages, voices, content, db, learn, media, pipeline, publish, remix, trends, web  # noqa: E402

db.init()


def item(title, source="a", summary="", popularity=0.5, age=1):
    return {"title": title, "url": "https://example.com", "summary": summary, "source": source,
            "published": time.time() - age * 3600, "popularity": popularity}


def fake_llm(system, prompt, schema, temperature=0.7, model=None):
    if "hooks" in schema.get("properties", {}):
        return {"hooks": ["Are your savings ready for what comes next this year?", "You could lose out if you ignore this change today"]}
    if "why_trending" in schema["properties"]:
        return {"why_trending": "news", "angle": "a", "viewer_benefit": "b", "monetization_fit": 8, "risk": 2}
    scene = {"voiceover": "This is a sentence with exactly enough words in it for testing purposes here",
             "on_screen": "Big news", "visual_query": "office"}
    return {"title": "Title <script>", "scenes": [scene] * 5, "caption": "Cap 99", "description": "Desc",
            "hashtags": ["AI", "#ai", "money tips", "#jobs", "#more", "#extra"], "audio_mood": "calm"}


def reset():
    net._resting.clear()
    for table in ("trends", "posts", "publications", "metrics", "meta", "jobs", "events"):
        db.execute(f"DELETE FROM {table}")


def draft():
    script = {**fake_llm("", "", {"properties": {}}), "hashtags": ["#AI"]}
    trend = db.insert("trends", run=1, title="t", url="", summary="", niche="ai", score=1)
    return db.insert("posts", trend_id=trend, status="draft", niche="ai", hook_style="question",
                     script=script, video="x.mp4", duration=30, warnings=[])


class Tests(unittest.TestCase):
    def setUp(self):
        reset()

    def test_feed_parsing_rss_and_atom(self):
        rss = b"<rss><channel><item><title>A &amp; B</title><link>https://x.y</link><pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>"
        atom = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>C</title><link href="https://z"/><updated>2026-12-22T10:00:00+00:00</updated></entry></feed>'
        self.assertEqual(trends.parse_feed(rss, "s")[0]["title"], "A & B")
        self.assertEqual(trends.parse_feed(atom, "s")[0]["url"], "https://z")
        self.assertTrue(trends.parse_feed(atom, "s")[0]["published"])

    def test_ranking_merges_filters_and_dedupes(self):
        items = [item("Nvidia stock market rally surges", "a"), item("Nvidia stock rally surges again", "b"),
                 item("Local bake sale this weekend"), item("AI agent takes jobs", age=200),
                 item("Retirement savings tax change announced")]
        got = trends.rank(items, used_titles=["Retirement savings tax change"])
        self.assertEqual(len(got), 1)

    def test_shortlist_is_at_most_ten_and_diverse(self):
        items = [item(f"stock alpha{i} bravo{i} delta{i} echo{i}") for i in range(30)]
        self.assertEqual(len(trends.rank(items)), 4)

    def test_trends_page_filters_by_category(self):
        topics = [item(f"stock alpha{i} bravo{i} delta{i} echo{i}") for i in range(12)] + [item("job hiring layoffs zulu")]
        with mock.patch.object(trends, "collect", return_value=topics):
            self.assertEqual(len(trends.shortlist()), 5)  # at most 4 per category in the overall list
        self.assertEqual(web.trends_page("investing").count("Make video"), 10)
        self.assertEqual(web.trends_page("").count("Make video"), 5)
        self.assertEqual(web.trends_page("career").count("Make video"), 1)

    def test_hashtags_and_numbers(self):
        self.assertEqual(content.fix_hashtags(["AI", "#ai", "money tips", "#jobs", "#a1", "#more"]),
                         ["#AI", "#moneytips", "#jobs", "#a1"])
        script = {"title": "t", "caption": "up 40%", "description": "", "scenes": [{"voiceover": "1,000 jobs", "on_screen": ""}]}
        self.assertEqual(content.unsupported_numbers(script, "1000 jobs"), ["40"])

    def test_foreign_script_is_detected(self):
        self.assertTrue(content.foreign_text({"description": "rivals are\u53d1\u58f0"}))
        self.assertFalse(content.foreign_text({"description": "Nvidia\u2019s streak \u2014 caf\u00e9"}))

    def test_remix_accepts_only_supported_links(self):
        self.assertEqual(remix.site_of("https://www.instagram.com/reel/abc/"), "instagram.com")
        for bad in ("http://127.0.0.1/x", "https://youtube.com.evil.example/x", "file:///etc/passwd"):
            self.assertIsNone(remix.site_of(bad))

    def test_remix_needs_text_and_flags_copying(self):
        link = "https://www.linkedin.com/posts/x"
        with mock.patch.object(remix, "public_text", return_value=""):
            self.assertRaises(RuntimeError, remix.remix, link, "too short")
            words = "This is a sentence with exactly enough words in it for testing purposes here about AI jobs"
            with mock.patch("agent.llm.chat_json", fake_llm), \
                    mock.patch.object(media, "render", return_value=(media.VIDEOS / "v.mp4", 30.0)):
                remix.remix(link, words)
        warnings = db.query("SELECT warnings FROM posts")[0]["warnings"]
        self.assertIn("NOT verified", warnings)
        self.assertIn("copied", warnings)

    def test_settings_and_sources_from_dashboard(self):
        base = {k: [v] for k, v in {
            "audience_timezone": "Asia/Kolkata", "posting_hours": "21, 8", "posts_per_day": "3", "generate_at": "07:30",
            "geo": "in", "voice": "hinglish-female", "niche_ai": "AI, agent", "subreddits": "r/IndiaInvestments"}.items()}
        try:
            self.assertRaises(ValueError, settings_pages.save_settings, {**base, "audience_timezone": ["Mars/Base"]})
            self.assertFalse(config.SETTINGS_FILE.exists())
            settings_pages.save_settings(base)
            self.assertEqual(config.CFG["general"]["posting_hours"], [8, 21])
            self.assertEqual(config.load()["sources"]["subreddits"], ["IndiaInvestments"])
            count = len(config.CFG["catalog"])
            settings_pages.add_source({"name": ["My Blog"], "url": ["https://example.com"], "method": ["news"]})
            self.assertEqual(len(config.CFG["catalog"]), count + 1)
            self.assertRaises(ValueError, settings_pages.add_source,
                              {"name": ["x"], "url": ["javascript:alert(1)"], "method": ["link"]})
            settings_pages.save_sources({"delete": [str(count)]})
            self.assertEqual(len(config.CFG["catalog"]), count)
        finally:
            config.SETTINGS_FILE.unlink(missing_ok=True)
            config.CFG.clear()
            config.CFG.update(config.load())

    def test_hindi_narration_is_stored_and_checked(self):
        script = {"scenes": [{"voiceover": "Save money"}]}
        with mock.patch("agent.llm.chat_json", return_value={"lines": ["पैसे बचाइए"]}) as llm_call:
            self.assertEqual(voices.narration(script, "hi"), ["पैसे बचाइए"])
            voices.narration(script, "hi")
        self.assertEqual(llm_call.call_count, 1)
        with mock.patch("agent.llm.chat_json", return_value={"lines": ["still English"]}):
            self.assertRaises(RuntimeError, voices.narration, {"scenes": [{"voiceover": "x"}]}, "hinglish")

    def test_recordings_are_opt_in_and_validated(self):
        self.assertFalse(web.save_recording(1, 1, "a.exe", b"x"))
        self.assertTrue(web.save_recording(1, 1, "a.m4a", b"x"))
        self.assertIsNone(voices.recording(1, 0))
        with mock.patch.dict(config.CFG["voice"], {"use_recordings": True}):
            self.assertEqual(voices.recording(1, 0).name, "scene1.m4a")

    def test_script_is_reviewed_before_the_video_is_made(self):
        trend_id = db.insert("trends", run=1, title="AI agent news", url="", summary="AI agent news", niche="ai",
                             score=1, source="x")
        trend = db.query("SELECT * FROM trends WHERE id=?", (trend_id,))[0]
        analysis = {"angle": "a", "viewer_benefit": "b"}
        with mock.patch("agent.llm.chat_json", fake_llm), mock.patch.object(content, "article_text", return_value=""), \
                mock.patch.object(media, "render", return_value=(media.VIDEOS / "v.mp4", 30.0)) as render:
            post = pipeline.make_post(trend, analysis, review=True)
            self.assertEqual(render.call_count, 0)
            self.assertIn("Script ready to check", web.review_page())
            pipeline.approve(post, ["youtube"])  # a script alone can never be published
            self.assertEqual(db.query("SELECT * FROM publications"), [])
            web.remake(post, {"hook": ["1"], "on_screen_0": ["New headline"], "cover_text": ["My cover"]})
        row = db.query("SELECT * FROM posts")[0]
        script = json.loads(row["script"])
        self.assertEqual(row["status"], "draft")
        self.assertTrue(script["scenes"][0]["voiceover"].startswith("Are your savings"))
        self.assertEqual((script["cover_text"], script["scenes"][0]["on_screen"]), ("My cover", "New headline"))

    def test_words_missing_from_source_are_flagged(self):
        found = content.unsupported_words("Chip shortages hit your wallets today", "US curbs on chip exports")
        self.assertIn("shortages", found)
        self.assertNotIn("today", found)

    def test_cover_is_full_size(self):
        from PIL import Image
        media.gradient(media.VIDEOS / "g.png", media.PALETTES[0], 1)
        media.make_cover(media.VIDEOS / "g.png", "A very long cover headline about money habits", media.VIDEOS / "c.png")
        self.assertEqual(Image.open(media.VIDEOS / "c.png").size, (1080, 1920))

    def test_article_text_skips_side_panels_and_people_photos(self):
        parser = content._Text()
        story = "The regulator halved the minimum application size for small company share sales this week."
        parser.feed(f"<aside><p>{'Join our paid founders programme today and grow faster than ever before. ' * 2}</p></aside>"
                    f"<article><p>{story}</p><p>{story}</p></article><p>{'An unrelated promotion that sits outside the story body text.'}</p>")
        self.assertNotIn("programme", parser.text())
        self.assertNotIn("promotion", parser.text())
        self.assertTrue(media.shows_people({"title": "President speaks", "tags": []}))
        self.assertFalse(media.shows_people({"title": "Gold coins", "tags": [{"name": "money"}]}))
        self.assertEqual(content.unsupported_words("SEBI's decision", "SEBI decision"), [])

    def test_hindi_voice_gives_hindi_text_everywhere(self):
        def hindi_llm(system, prompt, schema, temperature=0.7, model=None):
            return {"lines": ["पैसे बचाइए"] * schema["properties"]["lines"]["minItems"]}
        script = {"title": "Save", "caption": "Save money", "description": "How to save", "hashtags": ["#money"],
                  "cover_text": "Save now", "hooks": ["a", "b"], "scenes": [{"voiceover": "Save money", "on_screen": "Save"}]}
        with mock.patch("agent.llm.chat_json", hindi_llm):
            voices.localise(script)
        self.assertEqual(script["scenes"][0]["on_screen_hi"], "पैसे बचाइए")
        script["language"] = "hi"
        for text in (content.post_text(script, "title"), content.full_caption(script), content.description(script)):
            self.assertTrue(voices.is_devanagari(text))
        self.assertNotIn("Save money", content.full_caption(script))
        web.apply_edits(script, {"on_screen_0": ["New headline"], "voiceover_0": ["Save money"]})
        self.assertNotIn("on_screen_hi", script["scenes"][0])

    def test_hindi_text_is_drawn(self):
        from PIL import Image
        media.caption_layer(media.VIDEOS / "h.png", ["पैसे", "बचाइए"], 1)
        with Image.open(media.VIDEOS / "h.png") as img:
            self.assertEqual(img.mode, "RGBA")
            self.assertIsNotNone(img.getchannel("A").getbbox())
            self.assertEqual(img.getpixel((5, 5))[3], 0)

    def test_progress_moves_forward_and_records_time(self):
        with progress.job("Generate 2 video(s)", videos=2):
            with progress.span(50, 100):
                progress.step(50, "half way")
            progress.step(10, "earlier step")
            state = progress.snapshot()
        self.assertEqual((state["busy"], state["videos"], state["percent"]), (True, 2, 75))
        done = progress.snapshot()
        self.assertFalse(done["busy"])
        self.assertEqual(done["recent"][0]["state"], "done")
        with self.assertRaises(ValueError):
            with progress.job("x"):
                raise ValueError("boom")
        self.assertEqual(db.query("SELECT state FROM jobs ORDER BY id DESC")[0]["state"], "failed")

    def test_each_video_in_a_batch_has_its_own_percentage(self):
        with progress.job("Generate 2 video(s)", videos=2):
            with progress.span(50, 100), progress.video():
                progress.attach(2)
                progress.step(20, "rendering")
                job = progress.snapshot()["jobs"][0]
        self.assertEqual((job["percent"], job["item"], job["post_id"]), (60, 20, 2))

    def test_video_list_shows_status_and_pages(self):
        ids = [draft() for _ in range(7)]
        db.execute("UPDATE posts SET status='rejected' WHERE id=?", (ids[-1],))
        self.assertEqual(web.review_page().count("<h3>Title"), 5)
        self.assertEqual(web.review_page("10").count("<h3>Title"), 6)
        self.assertIn("Video rejected", web.review_page("all", "all"))
        with progress.job("Video", post_id=ids[0]):
            progress.step(40, "rendering")
            self.assertIn("Video creation in progress 40%", web.review_page("all"))

    def test_failing_services_are_skipped(self):
        import requests
        response = mock.Mock(status_code=429)
        down = mock.Mock(side_effect=requests.HTTPError(response=response))
        self.assertEqual(net.first_that_works([("A", down), ("B", lambda: "ok")]), "ok")
        self.assertEqual(net.first_that_works([("A", down), ("B", lambda: "ok")]), "ok")
        self.assertEqual(down.call_count, 1)  # resting after "too many requests"

    def test_caption_timing_covers_duration(self):
        times = media.word_times("one two three four", 4.0, [])
        self.assertEqual((times[0][0], times[-1][1]), (0.0, 4.0))
        spoken = media.word_times("one two", 2.0, [(0.1, 0.5), (0.9, 1.4)])
        self.assertEqual(spoken, [(0.0, 0.9), (0.9, 2.0)])

    def test_approve_picks_distinct_future_slots(self):
        for _ in range(3):
            pipeline.approve(draft(), ["instagram"])
        due = [r["due"] for r in db.query("SELECT due FROM publications")]
        self.assertEqual(len(set(due)), 3)
        self.assertTrue(all(d > time.time() for d in due))

    def test_only_approved_and_due_posts_publish_once(self):
        post = draft()
        with mock.patch.object(publish, "configured", return_value=True), \
                mock.patch.object(publish, "instagram_upload", return_value=("m1", "https://i/1")) as up:
            pipeline.publish_due()
            self.assertEqual(up.call_count, 0)  # not approved
            pipeline.approve(post, ["instagram"], int(time.time()) + 3600)
            pipeline.publish_due()
            self.assertEqual(up.call_count, 0)  # not due
            pipeline.publish_due(time.time() + 7200)
            pipeline.publish_due(time.time() + 7200)
            self.assertEqual(up.call_count, 1)

    def test_failed_upload_is_recorded_without_token(self):
        pipeline.approve(draft(), ["instagram"], int(time.time()) - 1)
        with mock.patch.object(publish, "configured", return_value=True), \
                mock.patch.object(publish, "instagram_upload", side_effect=RuntimeError("bad access_token=SECRET123")):
            pipeline.publish_due()
        row = db.query("SELECT * FROM publications")[0]
        self.assertEqual(row["status"], "failed")
        self.assertNotIn("SECRET123", row["error"])

    def test_stale_posts_are_not_flushed(self):
        pipeline.approve(draft(), ["instagram"], int(time.time()) - 3 * 86400)
        with mock.patch.object(publish, "configured", return_value=True), \
                mock.patch.object(publish, "instagram_upload") as up:
            pipeline.publish_due()
        self.assertEqual(up.call_count, 0)
        self.assertEqual(db.query("SELECT status FROM publications")[0]["status"], "failed")

    def test_learning_prefers_better_hours(self):
        for hour_offset, views in ((0, 10000), (1, 10)):
            for day in range(5):
                post = draft()
                due = int(time.time()) - (5 + day) * 86400 + hour_offset * 3600
                pid = db.execute("INSERT INTO publications(post_id,platform,status,due) VALUES(?, 'youtube','published',?)",
                                 (post, due))[0]
                db.execute("INSERT INTO metrics VALUES(?,?,?,?,?,?,?,?)", (pid, time.time(), views, 1, 0, 0, 0, 50))
        rows = learn.history()
        good = max(rows, key=lambda r: r["views"])["hour"]
        bad = min(rows, key=lambda r: r["views"])["hour"]
        self.assertEqual(learn.hour_order("youtube", [bad, good], explore=0), [good, bad])

    def test_generate_builds_requested_drafts(self):
        topics = [item("AI agent automation news alpha"), item("stock market invest beta gamma"),
                  item("job hiring layoffs delta epsilon")]
        with mock.patch.object(trends, "collect", return_value=topics), \
                mock.patch("agent.llm.chat_json", fake_llm), \
                mock.patch.object(content, "article_text", return_value=""), \
                mock.patch.object(media, "render", return_value=(media.VIDEOS / "v.mp4", 30.0)):
            made = pipeline.generate(2)
        self.assertEqual(len(made), 2)
        script = json.loads(db.query("SELECT script FROM posts")[0]["script"])
        self.assertEqual(len(script["hashtags"]), 4)

    def test_dashboard_escapes_and_requires_token(self):
        import requests
        draft()
        server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            for path in web.PAGES:
                self.assertEqual(requests.get(base + path).status_code, 200)
            page = requests.get(base + "/").text
            self.assertNotIn("Title <script>", page)
            self.assertEqual(requests.post(base + "/reject", data={"id": 1}).status_code, 403)
            self.assertEqual(requests.get(base + "/", headers={"Host": "evil.example"}).status_code, 403)
            (media.VIDEOS / "r.mp4").write_bytes(b"0123456789")
            r = requests.get(base + "/video/r.mp4", headers={"Range": "bytes=2-4"})
            self.assertEqual((r.status_code, r.content), (206, b"234"))
        finally:
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
