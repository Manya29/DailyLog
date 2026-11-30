"""Claude features for Daily Log: note parsing, report writing, and a tool-using agent over the log.

Everything here is optional. Without the `anthropic` package or credentials the app uses reader.py
and the browser's templates instead.
"""
import json
import os
from collections import Counter
from datetime import date

import store

try:
    import anthropic
except ImportError:  # the app still works offline without the SDK
    anthropic = None

PARSE_MODEL = os.environ.get("DAILYLOG_MODEL", "claude-haiku-5-5")
AGENT_MODEL = os.environ.get("DAILYLOG_AGENT_MODEL", "claude-opus-5-5")
MAX_STEPS = 8  # hard cap on model turns per question

ENVS = ["dev", "uat", "preprod", "prod"]
CMSES = ["Agent", "Consumer", "4Business"]
REGIONS = ["SAN", "NE"]


class AgentError(Exception):
    pass


def ai_status():
    if anthropic is None:
        return {"ai": False, "reason": "Install the SDK first: py -m pip install anthropic"}
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return {"ai": False, "reason": "Set ANTHROPIC_API_KEY, then start Daily Log again"}
    return {"ai": True, "model": PARSE_MODEL, "agent_model": AGENT_MODEL}


_client = None


def client():
    global _client
    if _client is None:
        if not ai_status()["ai"]:
            raise AgentError("Claude is not set up")
        _client = anthropic.Anthropic(timeout=120.0, max_retries=2)
    return _client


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
Make one entry per distinct task. Notes may be in English or Hinglish ("aaj" = today, "kal" = yesterday).
Categories: deploy (releases, helm, rollouts, rollbacks of a release), cron (scheduled jobs), ticket (work on a
ticket or story), pr (raising, reviewing or merging pull requests), config (settings, credentials, secrets, scaling),
incident (outages, bugs, errors and their fixes), meeting, learning (reading, training, POCs), other.
Status: done unless the note says it is ongoing (in-progress), waiting on someone (blocked) or reverted (rolled-back).
"All CMS" means all three. "Both regions" means SAN and NE.
Never copy passwords, tokens or keys into any field."""


def parse_note(text, today):
    resp = client().messages.create(
        model=PARSE_MODEL,
        max_tokens=4000,
        system=PARSE_SYSTEM,
        output_config={
            "effort": "low",
            "format": {"type": "json_schema", "schema": {
                "type": "object",
                "properties": {"entries": {"type": "array", "items": ENTRY_SCHEMA}},
                "required": ["entries"],
                "additionalProperties": False,
            }},
        },
        messages=[{"role": "user", "content": f"Today is {today}.\n\nNote:\n{store.redact(text)}"}],
    )
    return json.loads(_text(resp))["entries"]


def write_text(instruction, entries):
    resp = client().messages.create(
        model=PARSE_MODEL,
        max_tokens=4000,
        system=("You write concise work updates for a DevOps/Drupal engineer from their own log entries. "
                "Plain text, short bullet points, no preamble. Never include secrets."),
        messages=[{"role": "user", "content": f"{instruction}\n\nLog entries (JSON):\n{json.dumps(entries)}"}],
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


def run_tool(name, args, drafts):
    if name == "search_entries":
        return tool_search_entries(**args)
    if name == "get_stats":
        return tool_get_stats(**args)
    if name == "list_open_items":
        return tool_list_open_items()
    if name == "get_day":
        return tool_get_day(**args)
    if name == "propose_entries":
        new = [{**e, "title": store.redact(e.get("title", "")), "details": store.redact(e.get("details", ""))}
               for e in args.get("entries", [])]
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
