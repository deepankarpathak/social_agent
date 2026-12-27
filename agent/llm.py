"""Local model through Ollama. No cloud calls, no tokens billed."""
import json

import requests

from .config import CFG


def chat_json(system, prompt, schema, temperature=0.7, model=None):
    url = CFG["llm"]["url"].rstrip("/")
    model = model or CFG["llm"]["model"]
    try:
        r = requests.post(f"{url}/api/chat", timeout=900, json={
            "model": model, "stream": False, "format": schema,
            "options": {"temperature": temperature, "num_ctx": 4096},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
    except requests.ConnectionError:
        raise RuntimeError(f"Ollama is not running at {url}. Open the Ollama app.") from None
    if r.status_code == 404:
        raise RuntimeError(f"Model missing. Run: ollama pull {model}")
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])
