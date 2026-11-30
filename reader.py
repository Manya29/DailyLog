"""Offline note reader: turns a free-text work note into draft log entries with rules, no AI.

It is the fallback when Claude is not available, and the baseline the eval compares Claude against.
"""
import re
from datetime import date, timedelta

import store

CMSES = ["Agent", "Consumer", "4Business"]

CAT_RULES = {
    "incident": [r"\b(incident|outage|down|hotfix|sev\s?\d|p1|p2|rca|root cause|issue|bug|error|fix(ed)?|broken|failing)\b", r"\broll(ed)?\s?back\b"],
    "cron": [r"\b(cron|crontab|scheduler|scheduled job|job schedule)\b"],
    "deploy": [r"\b(deploy(ed|ment)?|pipeline|helm|rollout|rolled out|release[ds]?|upgrade[ds]?|image|build \d+|aks|pods?)\b"],
    "pr": [r"\b(pr|pull request|merge[ds]?|review(ed)?|approv(ed|al)|commit(ted)?|branch)\b"],
    "config": [r"\b(config(uration)?|creds?|credentials?|password|rotat(e|ed|ion)|secret|apim|settings?|env var|basic[- ]?auth|key vault)\b"],
    "meeting": [r"\b(meeting|call|sync|standup|discussion|discussed|kt|demo|connect|catch ?up)\b"],
    "learning": [r"\b(learn(t|ed)?|read|explored?|poc|research(ed)?|studied|documentation|docs)\b"],
    "ticket": [r"\b(ticket|jira|story|task|sr|cr)\b"],
}
CAT_PRIORITY = ["cron", "incident", "deploy", "pr", "config", "ticket", "meeting", "learning"]


def _add_days(day, n):
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


def read_line(raw, base_day):
    text = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", raw).strip()  # list markers like "- ", "1. "
    low = text.lower()
    e = {"title": "", "details": "", "category": "other", "env": [], "cms": [], "region": [],
         "tickets": [], "status": "done", "date": base_day, "time": ""}

    pre = r"\bpre-?prod(uction)?\b|\btst\b"
    if re.search(pre, low):
        e["env"].append("preprod")
    if re.search(r"\bprod(uction)?\b|\blive\b", re.sub(pre, " ", low)):
        e["env"].append("prod")
    if re.search(r"\buat\b", low):
        e["env"].append("uat")
    if re.search(r"\bdev\b", low):
        e["env"].append("dev")

    if re.search(r"\ball (3|three) cms\b|\ball cms\b", low):
        e["cms"] = list(CMSES)
    else:
        if re.search(r"\bagent\b", low):
            e["cms"].append("Agent")
        if re.search(r"\bconsumer\b", low):
            e["cms"].append("Consumer")
        if re.search(r"\b4\s?business\b|\bbusiness\b|\b4b\b", low):
            e["cms"].append("4Business")

    if re.search(r"\bboth regions?\b|\bsan\s*(\+|and|&|/)\s*ne\b|\bne\s*(\+|and|&|/)\s*san\b", low):
        e["region"] = ["SAN", "NE"]
    else:
        if re.search(r"\bsan\b", low):
            e["region"].append("SAN")
        if re.search(r"\bne\b", low):
            e["region"].append("NE")

    tix = []
    for t in re.findall(r"\b[A-Z][A-Z0-9]{1,9}-\d+\b", text):
        if t not in tix:
            tix.append(t)
    for m in re.finditer(r"\bPR\s*#?\s*(\d{2,})\b", text, re.I):
        if f"PR {m.group(1)}" not in tix:
            tix.append(f"PR {m.group(1)}")
    e["tickets"] = tix

    best, best_score = None, 0
    for c in CAT_PRIORITY:
        score = sum(len(re.findall(p, low)) for p in CAT_RULES[c])
        if score > best_score:
            best, best_score = c, score
    if not best and any(not t.startswith("PR ") for t in tix):
        best = "ticket"
    e["category"] = best or "other"

    if re.search(r"\broll(ed)?\s?back\b|\breverted\b", low):
        e["status"] = "rolled-back"
    elif re.search(r"\bblocked\b|\bwaiting (for|on)\b|\bstuck\b|\bdependency\b", low):
        e["status"] = "blocked"
    elif re.search(r"\bpending\b|\bwip\b|\bin progress\b|\bworking on\b|\bstarted\b|\bongoing\b|\bcontinu(e|ing)\b|\btomorrow\b", low):
        e["status"] = "in-progress"

    if re.search(r"\byesterday\b|\bkal\b", low):
        e["date"] = _add_days(base_day, -1)
    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text)
    if m:
        e["time"] = f"{int(m.group(1)):02d}:{m.group(2)}"
    else:
        m = re.search(r"\b(1[0-2]|0?[1-9])\s?(am|pm)\b", low)
        if m:
            h = int(m.group(1)) % 12 + (12 if m.group(2) == "pm" else 0)
            e["time"] = f"{h:02d}:00"

    title = re.sub(r"^(today|aaj|yesterday|kal)\b[,:]?\s*", "", text, flags=re.I)
    title = re.sub(r"^(i|maine|we)\s+", "", title, flags=re.I)
    title = store.redact(title)
    if len(title) > 80:
        e["details"] = title
        cut = title[:80]
        sp = cut.rfind(" ")
        title = (cut[:sp] if sp > 40 else cut) + "…"
    e["title"] = title[:1].upper() + title[1:]
    return e


def read_note(note, base_day=None):
    """Split a note into one task per line (or per '; ') and read each one."""
    base_day = base_day or date.today().isoformat()
    parts = [p.strip() for p in re.split(r"\n+|;\s+", note or "")]
    return [read_line(p, base_day) for p in parts if len(p) > 2]
