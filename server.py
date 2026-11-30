"""Daily Log local server. Runs only on this computer (127.0.0.1), nothing is exposed to the network.

Start:  python server.py      then open http://127.0.0.1:4747
Optional AI: `pip install anthropic` and set ANTHROPIC_API_KEY to let Claude parse notes, write reports and
answer questions with its tools. Without it, the offline reader (reader.py) and report templates are used.
"""
import json
import os
import sys
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import agent
import reader
import store

HOST, PORT = "127.0.0.1", int(os.environ.get("DAILYLOG_PORT", "4747"))

# Errors from Claude are reported to the page as 502 so it can fall back to the offline version.
_API_ERRORS = (agent.AgentError,) + ((agent.anthropic.APIError,) if agent.anthropic else ())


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
            return self._send(200, agent.ai_status())
        self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            if self.path == "/api/entries":
                return self._send(201, store.add_entry(self._body()))
            if self.path == "/api/parse":
                b = self._body()
                return self._send(200, reader.read_note(b.get("text", ""), b.get("today") or date.today().isoformat()))
            if self.path == "/api/ai/parse":
                b = self._body()
                return self._send(200, agent.parse_note(b.get("text", ""), b.get("today") or date.today().isoformat()))
            if self.path == "/api/ai/write":
                b = self._body()
                return self._send(200, {"text": agent.write_text(b.get("instruction", ""), b.get("entries", []))})
            if self.path == "/api/ai/agent":
                b = self._body()
                return self._send(200, agent.answer(b.get("question", ""), b.get("today")))
        except _API_ERRORS as e:
            return self._send(502, {"error": getattr(e, "message", None) or str(e)})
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
    st = agent.ai_status()
    print(f"Daily Log running at {url}  (AI: {st['provider'] + ' ' + st['model'] if st['ai'] else 'offline reader - ' + st['reason']})")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
