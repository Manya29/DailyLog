"""AI features for Daily Log: note parsing, report writing, and a tool-using agent over the log.

Two providers, picked automatically (override with DAILYLOG_PROVIDER=claude|ollama|offline):
  claude  - the Claude API, when the `anthropic` package and ANTHROPIC_API_KEY are present
  ollama  - a free local model through Ollama (default qwen2.5:3b), when Ollama is running
Without either, the app uses reader.py and the browser's templates instead.
"""
import json
import os
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date

import reader
import store

try:
    import anthropic
except ImportError:  # the app still works without the SDK
    anthropic = None

PARSE_MODEL = os.environ.get("DAILYLOG_MODEL", "claude-haiku-5-5")
AGENT_MODEL = os.environ.get("DAILYLOG_AGENT_MODEL", "claude-opus-5-5")
OLLAMA_URL = os.environ.get("DAILYLOG_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("DAILYLOG_OLLAMA_MODEL", "qwen2.5:3b")
MAX_STEPS = 8  # hard cap on model turns per question

ENVS = ["dev", "uat", "preprod", "prod"]
CMSES = ["Agent", "Consumer", "4Business"]
REGIONS = ["SAN", "NE"]


class AgentError(Exception):
    pass


def _claude_ready():
    return anthropic is not None and bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


_ollama_seen = {"at": 0.0, "ok": False}


def _ollama_ready():
    """Is Ollama running with the model pulled? Cached for 30 seconds."""
    if time.time() - _ollama_seen["at"] < 30:
        return _ollama_seen["ok"]
    ok = False
    try:
        with urllib.request.urlopen(f"{OLLAMA_URL}/api/tags", timeout=2) as r:
            names = {m.get("name") for m in json.load(r).get("models", [])}
        ok = OLLAMA_MODEL in names or f"{OLLAMA_MODEL}:latest" in names
    except (OSError, ValueError):
        pass
    _ollama_seen.update(at=time.time(), ok=ok)
    return ok


def provider():
    pref = os.environ.get("DAILYLOG_PROVIDER", "auto").lower()
    if pref in ("auto", "claude") and _claude_ready():
        return "claude"
    if pref in ("auto", "ollama") and _ollama_ready():
        return "ollama"
    return None


def ai_status():
    p = provider()
    if p == "claude":
        return {"ai": True, "provider": "claude", "model": PARSE_MODEL, "agent_model": AGENT_MODEL}
    if p == "ollama":
        return {"ai": True, "provider": "ollama", "model": OLLAMA_MODEL, "agent_model": OLLAMA_MODEL}
    return {"ai": False, "reason": f"No AI found. Start Ollama with {OLLAMA_MODEL}, or set ANTHROPIC_API_KEY"}


_client = None


def client():
    global _client
    if _client is None:
        if not _claude_ready():
            raise AgentError("Claude is not set up")
        _client = anthropic.Anthropic(timeout=120.0, max_retries=2)
    return _client


def ollama_chat(payload, timeout=300):
    """One call to Ollama's /api/chat (non-streaming). Returns the reply message dict."""
    body = json.dumps({"model": OLLAMA_MODEL, "stream": False, "keep_alive": "10m",
                       "options": {"temperature": 0, "num_ctx": 8192}, **payload}).encode()
    req = urllib.request.Request(f"{OLLAMA_URL}/api/chat", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise AgentError(f"Ollama error {e.code}: {e.read().decode(errors='replace')[:200]}") from e
    except OSError as e:
        raise AgentError(f"Can't reach Ollama at {OLLAMA_URL}: {e}") from e
    if data.get("error"):
        raise AgentError(f"Ollama: {data['error']}")
    return data.get("message") or {}


def _text(resp):
    if resp.stop_reason == "refusal":
        raise AgentError("Claude declined this request")
    if resp.stop_reason == "max_tokens":
        raise AgentError("Claude's answer was cut off")
    return "".join(b.text for b in resp.content if b.type == "text").strip()


# ---------- Note parsing (structured outputs) ----------

ENTRY_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "Short, past tense, max 80 characters"},
        "details": {"type": "string", "description": "Extra facts from the note, or empty"},
        "category": {"type": "string", "enum": store.CATEGORIES},
        "env": {"type": "array", "items": {"type": "string", "enum": ENVS}},
        "cms": {"type": "array", "items": {"type": "string", "enum": CMSES}},
        "region": {"type": "array", "items": {"type": "string", "enum": REGIONS}},
        "tickets": {"type": "array", "items": {"type": "string"}, "description": 'Ticket ids like "OPS-123" or PR refs like "PR 30620"'},
        "status": {"type": "string", "enum": store.STATUSES},
        "date": {"type": "string", "description": "YYYY-MM-DD"},
        "time": {"type": "string", "description": "HH:MM, or empty if the note gives no time"},
    },
    "required": ["title", "details", "category", "env", "cms", "region", "tickets", "status", "date", "time"],
    "additionalProperties": False,
}

PARSE_SYSTEM = """You turn a software engineer's quick work note into structured log entries.
The engineer works on three Drupal CMS sites (Agent, Consumer, 4Business) on Azure AKS, in regions SAN and NE,
across environments dev, uat, preprod (also called tst) and prod ("live" means prod).
Make one entry per distinct task (usually one per line). Notes may be in English or Hinglish ("aaj" = today, "kal" = yesterday).

Categories: deploy (releases, helm, rollouts, rollbacks of a release), cron (scheduled jobs), ticket (work on a
ticket or story), pr (raising, reviewing or merging pull requests), config (settings, credentials, secrets, scaling),
incident (outages, bugs, errors and their fixes), meeting, learning (reading, training, POCs), other.
Status: done unless the note says it is ongoing (in-progress), waiting on someone (blocked) or reverted (rolled-back).

Tagging rules:
- env, cms and region: only values the note actually names. If the note doesn't name one, use an empty list [].
  "All CMS" means all three CMS. "Both regions" means SAN and NE. Never list values just because they exist.
- tickets: every ticket id like OPS-123 and every pull request, written as "PR <number>".
- date: today's date unless the note says yesterday/kal. time: HH:MM if the note gives a time, else "".
Never copy passwords, tokens or keys into any field.

Example. Note: "Reviewed PR 41200 for Consumer; kal Agent uat SAN pe deploy kiya"
Entries: [{"title": "Reviewed PR 41200 for Consumer", "details": "", "category": "pr", "env": [], "cms": ["Consumer"],
"region": [], "tickets": ["PR 41200"], "status": "done", "date": "<today>", "time": ""},
{"title": "Deployed Agent to uat SAN", "details": "", "category": "deploy", "env": ["uat"], "cms": ["Agent"],
"region": ["SAN"], "tickets": [], "status": "done", "date": "<yesterday>", "time": ""}]"""


NOTE_SCHEMA = {
    "type": "object",
    "properties": {"entries": {"type": "array", "items": ENTRY_SCHEMA}},
    "required": ["entries"],
    "additionalProperties": False,
}


def clean_entry(e, today=""):
    """Keep only known fields and allowed values. Local models don't always follow the schema exactly."""
    e = e if isinstance(e, dict) else {}
    lst = lambda v: list(dict.fromkeys(v if isinstance(v, list) else ([v] if isinstance(v, str) and v else [])))  # noqa: E731
    pick = lambda v, ok: [x for x in lst(v) if x in ok]  # noqa: E731
    cms = {c.lower(): c for c in CMSES}
    return {
        "title": str(e.get("title") or "").strip()[:160],
        "details": str(e.get("details") or "").strip(),
        "category": e.get("category") if e.get("category") in store.CATEGORIES else "other",
        "env": pick([str(x).lower() for x in lst(e.get("env"))], ENVS),
        "cms": [cms[str(x).lower()] for x in lst(e.get("cms")) if str(x).lower() in cms],
        "region": pick([str(x).upper() for x in lst(e.get("region"))], REGIONS),
        "tickets": [str(x).strip() for x in lst(e.get("tickets")) if str(x).strip()],
        "status": e.get("status") if e.get("status") in store.STATUSES else "done",
        "date": str(e.get("date") or today),
        "time": str(e.get("time") or ""),
    }


def parse_note(text, today, hybrid=True):
    """Note -> entries. With the local model, `hybrid` combines it with the rules (merge_with_rules)."""
    user = f"Today is {today}.\n\nNote:\n{store.redact(text)}"
    if provider() == "ollama":
        msg = ollama_chat({"format": NOTE_SCHEMA, "messages": [
            {"role": "system", "content": PARSE_SYSTEM + "\nReply with JSON only: {\"entries\": [...]}."},
            {"role": "user", "content": user}]})
        try:
            raw = json.loads(msg.get("content") or "{}").get("entries", [])
        except ValueError as e:
            raise AgentError("The local model returned invalid JSON") from e
        model = [clean_entry(e, today) for e in raw]
        return merge_with_rules(model, reader.read_note(text, today)) if hybrid else model
    resp = client().messages.create(
        model=PARSE_MODEL,
        max_tokens=4000,
        system=PARSE_SYSTEM,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": NOTE_SCHEMA}},
        messages=[{"role": "user", "content": user}],
    )
    return json.loads(_text(resp))["entries"]


WRITE_SYSTEM = ("You write concise work updates for a DevOps/Drupal engineer from their own log entries. "
                "Plain text, short bullet points, no preamble. Never include secrets.")


def write_text(instruction, entries):
    user = f"{instruction}\n\nLog entries (JSON):\n{json.dumps(entries)}"
    if provider() == "ollama":
        msg = ollama_chat({"messages": [{"role": "system", "content": WRITE_SYSTEM}, {"role": "user", "content": user}]})
        return (msg.get("content") or "").strip()
    resp = client().messages.create(
        model=PARSE_MODEL,
        max_tokens=4000,
        system=WRITE_SYSTEM,
        messages=[{"role": "user", "content": user}],
    )
    return _text(resp)


# ---------- Tools the agent can call ----------

def _strict(props, required=None):
    return {"type": "object", "properties": props, "required": required if required is not None else list(props),
            "additionalProperties": False}


DATE = {"type": "string", "description": 'YYYY-MM-DD, or "" for no limit'}
TOOLS = [
    {
        "name": "search_entries",
        "description": ("Search the work log. Every word in `query` must appear in an entry (title, details, tags, "
                        "tickets). Use \"\" for any filter you don't need. Returns entries newest first."),
        "strict": True,
        "input_schema": _strict({
            "query": {"type": "string", "description": 'Words to match, e.g. "basic auth" or "PR 30620", or ""'},
            "date_from": DATE,
            "date_to": DATE,
            "category": {"type": "string", "enum": [""] + store.CATEGORIES},
            "env": {"type": "string", "enum": [""] + ENVS},
            "cms": {"type": "string", "enum": [""] + CMSES},
            "status": {"type": "string", "enum": [""] + store.STATUSES},
            "limit": {"type": "integer", "description": "Max entries to return, 1 to 50"},
        }),
    },
    {
        "name": "get_stats",
        "description": "Counts for a date range: entries, deployments, prod changes, and totals by category, env, CMS and status.",
        "strict": True,
        "input_schema": _strict({"date_from": DATE, "date_to": DATE}),
    },
    {
        "name": "list_open_items",
        "description": "All entries still in progress or blocked, newest first.",
        "strict": True,
        "input_schema": _strict({}),
    },
    {
        "name": "get_day",
        "description": "Every entry logged on one day, in time order.",
        "strict": True,
        "input_schema": _strict({"date": {"type": "string", "description": "YYYY-MM-DD"}}),
    },
    {
        "name": "propose_entries",
        "description": ("Draft new log entries when the user asks you to log work. Nothing is saved: the drafts are "
                        "shown to the user, who edits and confirms them."),
        "strict": True,
        "input_schema": _strict({"entries": {"type": "array", "items": ENTRY_SCHEMA}}),
    },
]


def _brief(e):
    out = {k: e.get(k) for k in ("date", "time", "title", "category", "env", "cms", "region", "tickets", "status")}
    if e.get("details"):
        out["details"] = e["details"][:200]
    return out


def _in_range(e, date_from, date_to):
    d = e.get("date", "")
    return (not date_from or d >= date_from) and (not date_to or d <= date_to)


def tool_search_entries(query, date_from, date_to, category, env, cms, status, limit):
    words = [w for w in (query or "").lower().split() if w]
    hits = []
    for e in store.list_entries():
        if not _in_range(e, date_from, date_to):
            continue
        if category and e.get("category") != category:
            continue
        if env and env not in e.get("env", []):
            continue
        if cms and cms not in e.get("cms", []):
            continue
        if status and e.get("status") != status:
            continue
        hay = " ".join([e.get("title", ""), e.get("details", ""), e.get("category", ""), e.get("status", ""),
                        *e.get("env", []), *e.get("cms", []), *e.get("region", []), *e.get("tickets", [])]).lower()
        if all(w in hay for w in words):
            hits.append(e)
    n = max(1, min(int(limit or 20), 50))
    return {"total_matches": len(hits), "entries": [_brief(e) for e in hits[:n]]}


def tool_get_stats(date_from, date_to):
    rows = [e for e in store.list_entries() if _in_range(e, date_from, date_to)]
    return {
        "entries": len(rows),
        "deployments": sum(e.get("category") == "deploy" for e in rows),
        "prod_changes": sum("prod" in e.get("env", []) for e in rows),
        "days_with_entries": len({e.get("date") for e in rows}),
        "by_category": dict(Counter(e.get("category") for e in rows)),
        "by_env": dict(Counter(v for e in rows for v in e.get("env", []))),
        "by_cms": dict(Counter(v for e in rows for v in e.get("cms", []))),
        "by_status": dict(Counter(e.get("status") for e in rows)),
    }


def tool_list_open_items():
    rows = [e for e in store.list_entries() if e.get("status") in ("in-progress", "blocked")]
    return {"entries": [_brief(e) for e in rows[:50]]}


def tool_get_day(date):
    rows = sorted((e for e in store.list_entries() if e.get("date") == date), key=lambda e: e.get("time", ""))
    return {"date": date, "entries": [_brief(e) for e in rows]}


TOOL_BY_NAME = {t["name"]: t for t in TOOLS}


def fit_args(name, args):
    """Make a tool call match its schema: drop unknown fields, fill missing ones, blank invalid enum values.

    Claude's `strict` tools already guarantee this; local models need the help.
    """
    if name not in TOOL_BY_NAME:
        raise ValueError(f"Unknown tool: {name}. Available: {', '.join(TOOL_BY_NAME)}")
    if isinstance(args, str):
        args = json.loads(args or "{}")
    props = TOOL_BY_NAME[name]["input_schema"]["properties"]
    out = {}
    for key, spec in props.items():
        v = (args or {}).get(key)
        if spec["type"] == "integer":
            try:
                out[key] = int(v)
            except (TypeError, ValueError):
                out[key] = 20
        elif spec["type"] == "array":
            out[key] = v if isinstance(v, list) else []
        else:
            v = "" if v is None else str(v)
            out[key] = v if "enum" not in spec or v in spec["enum"] else ""
    return out


def run_tool(name, args, drafts):
    args = fit_args(name, args)
    if name == "search_entries":
        return tool_search_entries(**args)
    if name == "get_stats":
        return tool_get_stats(**args)
    if name == "list_open_items":
        return tool_list_open_items()
    if name == "get_day":
        return tool_get_day(**args)
    if name == "propose_entries":
        new = []
        for e in args.get("entries", []):
            e = clean_entry(e, date.today().isoformat())
            new.append({**e, "title": store.redact(e["title"]), "details": store.redact(e["details"])})
        drafts.extend(new)
        return {"drafted": len(new), "note": "Shown to the user as drafts. Nothing is saved until they confirm."}
    raise ValueError(f"Unknown tool: {name}")


def _summary(name, result):
    if name == "propose_entries":
        return f"drafted {result['drafted']} entries"
    if name == "get_stats":
        return f"{result['entries']} entries, {result['deployments']} deployments, {result['prod_changes']} prod changes"
    if name == "search_entries":
        return f"{result['total_matches']} matching entries"
    return f"{len(result.get('entries', []))} entries"


# ---------- The agent loop ----------

AGENT_SYSTEM = """You are the assistant inside Daily Log, one software engineer's personal work journal.
You can only see the log through your tools, so look things up before answering and never invent entries.
Plan briefly, then call tools; you can call several at once when they don't depend on each other.
Which tool to use:
- A period ("last 7 days", "this week", "in November"): search_entries with date_from and date_to, and get_stats
  for counts. Work out the dates from today's date.
- One specific day: get_day.
- Anything open, pending or blocked: list_open_items.
- A ticket, PR, CMS, environment or topic: search_entries with a query or filters.
If the question has several parts, call a tool for each part before you answer. Don't say you will check
something later: check it now, then answer.
Answer in plain text: one or two sentences, or a few short bullets. Mention dates like "12 Nov" and ticket or PR ids
when they help. If the log has nothing relevant, say so.
When the user asks you to log or add work, call propose_entries. The entries become drafts the user reviews in the app,
so tell them the drafts are ready to check and save.
Never include passwords, tokens or keys in anything you write."""


def run_agent(question, today=None, llm=None):
    """Answer a question about the log with a tool-use loop.

    Returns {"text", "steps": [{"tool", "input", "summary", "error"}], "drafts": [...], "model"}.
    `llm` is the Anthropic client; tests pass a fake one.
    """
    llm = llm or client()
    today = today or date.today().isoformat()
    weekday = date.fromisoformat(today).strftime("%A")
    messages = [{"role": "user", "content": f"Today is {weekday}, {today}.\n\n{question}"}]
    steps, drafts = [], []
    resp = None

    for _ in range(MAX_STEPS):
        resp = llm.beta.messages.create(
            model=AGENT_MODEL,
            max_tokens=16000,
            system=AGENT_SYSTEM,
            tools=TOOLS,
            messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # if this model declines, the API retries on a fallback model
        )
        if resp.stop_reason == "refusal":
            return {"text": "Claude declined to answer that.", "steps": steps, "drafts": drafts, "model": AGENT_MODEL}
        messages.append({"role": "assistant", "content": resp.content})  # keep every block, as the API expects
        if resp.stop_reason == "pause_turn":
            continue
        uses = [b for b in resp.content if b.type == "tool_use"]
        if not uses:
            break

        results = []
        for u in uses:  # all results go back in one user message
            step = {"tool": u.name, "input": u.input, "summary": "", "error": False}
            try:
                out = run_tool(u.name, u.input, drafts)
                step["summary"] = _summary(u.name, out)
                results.append({"type": "tool_result", "tool_use_id": u.id, "content": json.dumps(out)})
            except Exception as e:  # noqa: BLE001 - the model sees the error and can recover
                step.update(summary=str(e), error=True)
                results.append({"type": "tool_result", "tool_use_id": u.id, "content": f"Error: {e}", "is_error": True})
            steps.append(step)
        messages.append({"role": "user", "content": results})
    else:
        return {"text": f"I stopped after {MAX_STEPS} steps without a final answer. Try a narrower question.",
                "steps": steps, "drafts": drafts, "model": AGENT_MODEL}

    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if resp.stop_reason == "max_tokens":
        text += "\n\n(Answer cut off.)"
    return {"text": text or "Done.", "steps": steps, "drafts": drafts, "model": AGENT_MODEL}


def run_agent_ollama(question, today=None, chat=None):
    """Same agent as run_agent, on a local Ollama model. `chat` is ollama_chat; tests pass a fake."""
    chat = chat or ollama_chat
    today = today or date.today().isoformat()
    weekday = date.fromisoformat(today).strftime("%A")
    tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                               "parameters": t["input_schema"]}} for t in TOOLS]
    messages = [{"role": "system", "content": AGENT_SYSTEM},
                {"role": "user", "content": f"Today is {weekday}, {today}.\n\n{question}"}]
    steps, drafts = [], []
    for _ in range(MAX_STEPS):
        msg = chat({"messages": messages, "tools": tools})
        calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        if not calls:
            return {"text": (msg.get("content") or "").strip() or "Done.", "steps": steps, "drafts": drafts,
                    "model": OLLAMA_MODEL}
        for c in calls:
            fn = c.get("function") or {}
            name = fn.get("name", "")
            step = {"tool": name, "input": fn.get("arguments") or {}, "summary": "", "error": False}
            try:
                out = run_tool(name, step["input"], drafts)
                step["input"] = fit_args(name, step["input"])
                step["summary"] = _summary(name, out)
                content = json.dumps(out)
            except Exception as e:  # noqa: BLE001 - the model sees the error and can recover
                step.update(summary=str(e), error=True)
                content = f"Error: {e}"
            steps.append(step)
            messages.append({"role": "tool", "tool_name": name, "content": content})
    return {"text": f"I stopped after {MAX_STEPS} steps without a final answer. Try a narrower question.",
            "steps": steps, "drafts": drafts, "model": OLLAMA_MODEL}


def answer(question, today=None):
    """Run the agent on whichever provider is available."""
    p = provider()
    if p == "claude":
        return run_agent(question, today)
    if p == "ollama":
        return run_agent_ollama(question, today)
    raise AgentError("No AI provider is available")


def merge_with_rules(model_entries, rule_entries):
    """Hybrid parse for the local model: it decides the category and writes the title and details, and the rules
    supply everything pattern matching gets right (status, env, CMS, region, tickets, date, time).
    Chosen on eval notes 1-30 and measured on held-out notes 31-60 (see README).
    Used only when both split the note into the same number of tasks; otherwise the model's entries stand."""
    if len(model_entries) != len(rule_entries):
        return model_entries
    return [{**r, "category": m["category"], "title": m["title"] or r["title"], "details": m["details"] or r["details"]}
            for m, r in zip(model_entries, rule_entries)]
