"""Daily Log local server. Runs only on this computer (127.0.0.1), nothing is exposed to the network.

Start:  python server.py      then open http://127.0.0.1:4747
Optional AI: set ANTHROPIC_API_KEY in your environment to let Claude parse notes and write summaries.
Without a key, the page uses its built-in offline parser and summary templates.
"""
import json
import os
import sys
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import store

HOST, PORT = "127.0.0.1", int(os.environ.get("DAILYLOG_PORT", "4747"))
MODEL = os.environ.get("DAILYLOG_MODEL", "claude-haiku-5-5")

PARSE_PROMPT = """You turn a software engineer's quick work note into structured log entries.
The engineer works on MoMo CMS (Drupal) sites: Agent CMS, Consumer CMS, 4Business CMS, on Azure AKS
with regions SAN and NE, environments dev, uat, preprod (also called tst), prod.
Return ONLY a JSON array. One object per distinct task in the note. Fields:
title (short, past tense, max 80 chars), details (extra facts, may be empty),
category (one of: deploy, cron, ticket, pr, config, incident, meeting, learning, other),
env (array from: dev, uat, preprod, prod), cms (array from: Agent, Consumer, 4Business),
region (array from: SAN, NE), tickets (array of ticket ids or PR refs like "PR 30620"),
status (one of: done, in-progress, blocked, rolled-back), date (YYYY-MM-DD, today is {today}), time (HH:MM or empty).
Never copy passwords, tokens or keys into any field."""


def call_claude(system, user, max_tokens=1200):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    body = json.dumps({
        "model": MODEL,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }).encode()
    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages", data=body, method="POST",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        data = json.load(r)
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, payload, ctype="application/json"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(store.ROOT, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if self.path == "/api/entries":
            return self._send(200, store.list_entries())
        if self.path == "/api/status":
            return self._send(200, {"ai": bool(os.environ.get("ANTHROPIC_API_KEY")), "model": MODEL})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            if self.path == "/api/entries":
                return self._send(201, store.add_entry(self._body()))
            if self.path == "/api/ai/parse":
                b = self._body()
                out = call_claude(PARSE_PROMPT.replace("{today}", b.get("today", "")), store.redact(b.get("text", "")))
                if out is None:
                    return self._send(501, {"error": "no key"})
                start, end = out.find("["), out.rfind("]")
                return self._send(200, json.loads(out[start:end + 1]))
            if self.path == "/api/ai/write":
                b = self._body()
                system = ("You write concise work updates for a DevOps/Drupal engineer from their own log entries. "
                          "Plain text, short bullet points, no preamble. Never include secrets.")
                out = call_claude(system, f"{b.get('instruction','')}\n\nLog entries (JSON):\n{json.dumps(b.get('entries', []))}")
                if out is None:
                    return self._send(501, {"error": "no key"})
                return self._send(200, {"text": out.strip()})
        except urllib.error.HTTPError as e:
            return self._send(502, {"error": f"Claude API error {e.code}"})
        except Exception as e:  # noqa: BLE001
            return self._send(400, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def do_PUT(self):
        if self.path.startswith("/api/entries/"):
            e = store.update_entry(self.path.rsplit("/", 1)[1], self._body())
            return self._send(200 if e else 404, e or {"error": "not found"})
        self._send(404, {"error": "not found"})

    def do_DELETE(self):
        if self.path.startswith("/api/entries/"):
            ok = store.delete_entry(self.path.rsplit("/", 1)[1])
            return self._send(200 if ok else 404, {"ok": ok})
        self._send(404, {"error": "not found"})


if __name__ == "__main__":
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}"
    print(f"Daily Log running at {url}  (AI: {'on' if os.environ.get('ANTHROPIC_API_KEY') else 'offline parser'})")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
