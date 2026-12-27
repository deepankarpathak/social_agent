# Social Agent

Runs on your Mac. Finds trending AI / money / tech / career topics, shortlists 10, analyses them, makes
2-3 vertical videos a day, waits for your approval, posts to YouTube Shorts and Instagram Reels at the best
time, and learns from the results. **No Claude tokens are used to run it**: the writing is done by a free
local model (Ollama).

## Run it

1. Keep this folder somewhere permanent, e.g. `~/social-agent`. After moving it, run `./setup.sh` again.
2. Install Ollama (free) from https://ollama.com/download and open it.
3. In Terminal:

```bash
cd ~/social-agent
```
```bash
./setup.sh
```
```bash
./agent.sh test-video
```
```bash
./run.sh
```

4. Open http://127.0.0.1:8787, press **Generate now**, wait several minutes, refresh.
5. Watch each video, check the source and any warnings, edit text, then **Approve**.

You can use it this way with no accounts connected: download the MP4, post it yourself, and mark it as
"Posted manually" on the Schedule page.

Start at login (optional): `./autostart.sh install`

## Script review, openings and covers

With **Let me check scripts before videos are made** on (Settings; on by default), drafts appear on the Review
page as scripts. The source is on the left, your script on the right. Pick one of three opening lines, fix
anything marked **Not in the source** (a rough word match, not a fact check), set the cover text and press
**Make video**. Each video gets a cover image, shown as its first frame and available to download.

## Progress, statuses and backups

The header shows how far the current work has got, and **Activity** (bottom right) opens a log with timestamps
and the time each job took. Each video shows its status. The Review page lists 5 videos, newest first; choose
10, 20 or All, and filter by status. If a site refuses a request, the agent asks another one: news search for
blocked sources, Bing News for Google News, and Wikimedia Commons for Openverse pictures.

## Remix a post you liked

On the Review page, paste a YouTube, Instagram or LinkedIn link and press **Make my version**. The agent reads
only the public title and description (it never downloads the video), so for most Instagram and LinkedIn posts
paste the caption or spoken words too. It writes a new script; verify its claims before posting.

## Voice, pictures and music

On **Settings**: listen to the voices (Indian English male/female, child, US, British), set speed and pitch, and
choose the background and music. Photos come from Openverse (public domain / CC0); with a free Pexels key you get
moving stock video, which looks much better. Put your own pictures in `assets/backgrounds/` and tracks in
`assets/music/`. Use **Remake video** on a draft to try a new look without rewriting the script.

## Hindi, Hinglish and your own voice

Pick the voice on **Settings**. For Hindi and Hinglish, the narration is translated by a second local model
(`ollama pull gemma3:4b`); on-screen text stays in English. Check and edit the Hindi lines under
**Edit narration** on each draft, then **Remake video**. There is no real Hindi child voice; that option is a
raised-pitch adult voice.

To use your own voice, tick **Use my own voice recordings** on Settings, then upload one audio file per scene
(m4a, mp3, wav or aac) on the draft and press **Remake video**.

## Optional free keys (put in `.env`)

- **Pexels** (real stock footage instead of gradient backgrounds): https://www.pexels.com/api/
- **YouTube API key** (trending Shorts as a source): Google Cloud Console > Credentials > API key.

## Connect YouTube (about 10 minutes)

1. https://console.cloud.google.com : create a project.
2. Enable **YouTube Data API v3** and **YouTube Analytics API**.
3. Google Auth Platform: user type External, add yourself, then set publishing status to **In production**
   (in "Testing" the login expires every 7 days). You do not need to submit for verification for your own use.
4. Clients > create OAuth client of type **Desktop app**, download the JSON, save it as `data/client_secret.json`.
5. `./agent.sh youtube-auth` and sign in with your channel (click through the "unverified app" notice).

Approved videos upload straight away and YouTube publishes them at the chosen time, even if your Mac is off.
To cancel one after upload, use YouTube Studio.

## Connect Instagram (about 15 minutes)

1. Switch Instagram to a **Creator** or **Business** account and link it to a Facebook Page.
2. https://developers.facebook.com : create an app with the Instagram API using **Facebook Login for Business**.
   For your own account, Standard Access is enough (no App Review).
3. Graph API Explorer: choose your app and generate a user token with `instagram_basic`,
   `instagram_content_publish`, `instagram_manage_insights`, `pages_show_list`, `pages_read_engagement`
   (add `business_management` if your Page is not listed).
4. `./agent.sh instagram-setup` and paste the App ID, App Secret and token.

Instagram has no API scheduling, so **the Mac must be on at posting time**. A post more than a day late is
held for you to retry.

## Commands

`./agent.sh doctor | trends | generate | prototype | test-video | publish-due | metrics | youtube-auth | instagram-setup`

Change audience, topics, voice and posting times on the dashboard's **Settings** page, and websites on the
**Sources** page; they apply without a restart. Defaults (and the AI model) are in `config.toml` and
`sources.json`; restart `./run.sh` after editing those files.

## How it improves

After a post is 48 hours old its numbers (views, engagement, watch %) adjust topic weights, hook style and
posting hour, and the best and worst hooks are shown to the writer. It needs a few weeks of posts to mean much.

## Ask Claude about your channel (optional, uses tokens only when you chat)

```bash
.tools/uv pip install --python .venv/bin/python -r requirements-mcp.txt
```
```bash
claude mcp add social-agent --env PYTHONPATH="$PWD" -- "$PWD/.venv/bin/python" -m agent.mcp_server
```

It can read topics, drafts and performance. It cannot approve or publish.

## Limits worth knowing

- **Trending audio:** neither API lets an app find or attach platform trending music. The agent uses a
  voice-over plus your own royalty-free tracks in `assets/music/`. To use a trending sound, download the MP4
  and post it from the phone app.
- **Instagram trends:** there is no official "trending Reels" feed. Trends come from Google, news, tech feeds,
  Hacker News, Reddit and (optionally) YouTube and Instagram hashtags.
- **Earnings:** short videos pay far less per view than long ones, and Instagram mostly pays through
  sponsors and affiliates rather than views. High finance/tech ad rates apply mainly to long-form YouTube.
- **Monetization risk:** YouTube removes monetization from channels that are mass-produced or templated.
  Edit the scripts, add your own view, vary the format, and prefer 1-2 good videos over 3 weak ones.
- **Accuracy:** a small local model makes mistakes. Read every script before approving, especially money claims.
- **AI disclosure:** uploads are labelled as AI-generated / altered content.
- **Voice:** the default `edge` voice is a free, unofficial use of Microsoft's service and sends the script
  text to it. For fully offline use set `engine = "say"`.

## Tests

```bash
.venv/bin/python -W ignore -m unittest discover -s tests
```
