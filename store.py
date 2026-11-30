"""Shared storage for Daily Log. Entries live in data/entries.json on this machine only."""
import json
import os
import re
import tempfile
import threading
import uuid
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(ROOT, "data")
DATA_FILE = os.path.join(DATA_DIR, "entries.json")
_lock = threading.Lock()

CATEGORIES = ["deploy", "cron", "ticket", "pr", "config", "incident", "meeting", "learning", "other"]
STATUSES = ["done", "in-progress", "blocked", "rolled-back"]

# Never keep secrets in the log, even if they get typed in by mistake.
_SECRET = re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key)\b(\s*[:=]\s*|\s+is\s+)(\S+)")


def redact(text):
    if not isinstance(text, str):
        return text
    return _SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", text)


def _read():
    if not os.path.exists(DATA_FILE):
        return []
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return []


def _write(entries):
    os.makedirs(DATA_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)


def _as_list(v):
    if v is None:
        return []
    if isinstance(v, str):
        return [s.strip() for s in v.split(",") if s.strip()]
    return [str(s).strip() for s in v if str(s).strip()]


def normalize(e, existing=None):
    now = datetime.now()
    base = dict(existing or {})
    base.update({k: v for k, v in e.items() if v is not None})
    out = {
        "id": base.get("id") or uuid.uuid4().hex[:12],
        "date": base.get("date") or now.strftime("%Y-%m-%d"),
        "time": base.get("time") or now.strftime("%H:%M"),
        "title": redact((base.get("title") or "").strip())[:160] or "Untitled",
        "details": redact((base.get("details") or "").strip())[:4000],
        "category": base.get("category") if base.get("category") in CATEGORIES else "other",
        "env": [x.lower() for x in _as_list(base.get("env"))],
        "cms": _as_list(base.get("cms")),
        "region": [x.upper() for x in _as_list(base.get("region"))],
        "tickets": _as_list(base.get("tickets")),
        "status": base.get("status") if base.get("status") in STATUSES else "done",
        "source": base.get("source") or "manual",
        "created": base.get("created") or now.isoformat(timespec="seconds"),
    }
    return out


def list_entries():
    with _lock:
        items = _read()
    return sorted(items, key=lambda x: (x.get("date", ""), x.get("time", "")), reverse=True)


def add_entry(e):
    with _lock:
        items = _read()
        entry = normalize(e)
        items.append(entry)
        _write(items)
    return entry


def update_entry(entry_id, e):
    with _lock:
        items = _read()
        for i, cur in enumerate(items):
            if cur.get("id") == entry_id:
                items[i] = normalize({**e, "id": entry_id}, cur)
                _write(items)
                return items[i]
    return None


def delete_entry(entry_id):
    with _lock:
        items = _read()
        kept = [x for x in items if x.get("id") != entry_id]
        if len(kept) == len(items):
            return False
        _write(kept)
    return True
