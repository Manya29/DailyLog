"""Score a note parser against hand-labelled notes (evals/cases.jsonl).

  python evals/run_eval.py                    # offline rule-based reader (free, no network)
  python evals/run_eval.py --parser claude    # Claude parser: needs ANTHROPIC_API_KEY, makes 60 API calls

Each expected entry is compared field by field with the parser's entry at the same position.
Missing entries count as wrong on every field; extra entries are reported separately.
Lists (env, cms, region, tickets) are compared as sets. Results go to evals/results.md and
evals/last_run_<parser>.json (every miss, for error analysis).
"""
import argparse
import json
import os
import sys
import time
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import agent  # noqa: E402
import reader  # noqa: E402

TODAY = "2026-11-30"  # fixed so relative dates ("kal", "yesterday") have one right answer
FIELDS = ["category", "env", "cms", "region", "tickets", "status", "date"]
LISTS = {"env", "cms", "region", "tickets"}


def expected_entry(raw):
    e = {"env": [], "cms": [], "region": [], "tickets": [], "status": "done", "date": 0, **raw}
    e["date"] = (date.fromisoformat(TODAY) + timedelta(days=e["date"])).isoformat()
    return e


def same(field, want, got):
    if field in LISTS:
        norm = (lambda xs: {str(x).strip().upper() for x in (xs or [])})
        return norm(want) == norm(got)
    return str(want).strip().lower() == str(got or "").strip().lower()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--parser", choices=["offline", "ollama", "ollama-hybrid", "claude", "claude-hybrid"], default="offline")
    ap.add_argument("--limit", type=int, default=0, help="only the first N cases")
    args = ap.parse_args()

    if args.parser == "offline":
        parse, label = (lambda note: reader.read_note(note, TODAY)), "offline rules (reader.py)"
    else:
        prov, hybrid = args.parser.split("-")[0], args.parser.endswith("-hybrid")
        os.environ["DAILYLOG_PROVIDER"] = prov
        if agent.provider() != prov:
            sys.exit(f"{prov} is not available: {agent.ai_status().get('reason', '')}")
        model = agent.OLLAMA_MODEL if prov == "ollama" else agent.PARSE_MODEL
        # Model outputs are cached per note, so the hybrid run reuses the same answers instead of calling again.
        cache_path = os.path.join(HERE, ".cache", f"{model.replace(':', '_')}.json")
        cache = json.load(open(cache_path, encoding="utf-8")) if os.path.exists(cache_path) else {}

        def parse(note):
            key = "\n".join([agent.PARSE_SYSTEM, TODAY, note])
            if key not in cache:
                cache[key] = agent.parse_note(note, TODAY, hybrid=False)
                os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                json.dump(cache, open(cache_path, "w", encoding="utf-8"))
            out = cache[key]
            return agent.merge_with_rules(out, reader.read_note(note, TODAY)) if hybrid else out

        label = (f"local {model} (Ollama)" if prov == "ollama" else f"claude ({model})") + (" for category, rules for the rest" if hybrid else "")

    with open(os.path.join(HERE, "cases.jsonl"), encoding="utf-8") as f:
        cases = [json.loads(line) for line in f if line.strip()]
    if args.limit:
        cases = cases[: args.limit]

    right = {k: 0 for k in FIELDS}
    total = exact = notes_exact = extra = errors = 0
    misses = []
    t0 = time.time()
    for c in cases:
        want = [expected_entry(x) for x in c["expected"]]
        try:
            got = parse(c["note"])
        except Exception as e:  # noqa: BLE001 - an API failure scores as all-wrong for this note
            got, errors = [], errors + 1
            misses.append({"id": c["id"], "note": c["note"], "error": str(e)})
        extra += max(0, len(got) - len(want))
        note_ok = len(got) == len(want)
        for i, w in enumerate(want):
            g = got[i] if i < len(got) else {}
            total += 1
            wrong = [k for k in FIELDS if not same(k, w[k], g.get(k))]
            for k in FIELDS:
                right[k] += k not in wrong
            if wrong:
                note_ok = False
                misses.append({"id": c["id"], "note": c["note"], "entry": i,
                               "wrong": {k: {"expected": w[k], "got": g.get(k)} for k in wrong}})
            else:
                exact += 1
        notes_exact += note_ok
    secs = time.time() - t0

    pct = lambda n, d: f"{100 * n / d:.1f}%" if d else "n/a"  # noqa: E731
    field_acc = sum(right.values()) / (total * len(FIELDS))
    print(f"\n{label}: {len(cases)} notes, {total} expected entries, {secs:.1f}s")
    print(f"  field accuracy   {100 * field_acc:.1f}%")
    print(f"  entries exact    {pct(exact, total)}")
    print(f"  notes exact      {pct(notes_exact, len(cases))}")
    for k in FIELDS:
        print(f"    {k:<9} {pct(right[k], total)}")
    print(f"  extra entries: {extra}   failed calls: {errors}")

    with open(os.path.join(HERE, f"last_run_{args.parser}.json"), "w", encoding="utf-8") as f:
        json.dump({"parser": label, "misses": misses}, f, indent=1, ensure_ascii=False)

    row = (f"| {date.today().isoformat()} | {label} | {len(cases)} | {100 * field_acc:.1f}% | {pct(exact, total)} | "
           f"{pct(notes_exact, len(cases))} | " + " | ".join(pct(right[k], total) for k in FIELDS) + " |")
    path = os.path.join(HERE, "results.md")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Parser eval results\n\nGenerated by `evals/run_eval.py`. One row per run.\n\n"
                    "| Run date | Parser | Notes | Field accuracy | Entries exact | Notes exact | "
                    + " | ".join(FIELDS) + " |\n|" + "---|" * (6 + len(FIELDS)) + "\n")
    with open(path, "a", encoding="utf-8") as f:
        f.write(row + "\n")


if __name__ == "__main__":
    main()
