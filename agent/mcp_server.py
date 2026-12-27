"""Optional: let Claude read your agent's data. Uses Claude tokens only when you chat.
It can read topics, drafts and performance, and cannot approve or publish anything."""
import json

from mcp.server.fastmcp import FastMCP

from . import db, learn

mcp = FastMCP("social-agent")


@mcp.tool()
def top_topics() -> list:
    """Latest shortlisted topics with the local analysis."""
    return db.query("""SELECT title, url, niche, score, analysis FROM trends
        WHERE run=(SELECT MAX(run) FROM trends) ORDER BY score DESC""")


@mcp.tool()
def drafts() -> list:
    """Videos waiting for approval."""
    return [{**r, "script": json.loads(r["script"])} for r in
            db.query("SELECT id, niche, script, warnings FROM posts WHERE status='draft' ORDER BY id DESC LIMIT 10")]


@mcp.tool()
def performance() -> dict:
    """Recent results and what the agent has learned."""
    rows = db.query("""SELECT p.niche, p.hook_style, x.platform, x.url, m.views, m.likes, m.comments, m.shares,
        m.saves, m.watch_pct FROM metrics m JOIN publications x ON x.id=m.publication_id
        JOIN posts p ON p.id=x.post_id ORDER BY x.due DESC LIMIT 40""")
    return {"posts": rows, "weights": {k: learn.weights(k) for k in ("niche", "hook_style", "hour")}}


if __name__ == "__main__":
    db.init()
    mcp.run()
