# Daily Log ✦ an AI work-journal agent

Write what you did in plain words, the way you'd message a teammate. Daily Log turns it into structured task records, keeps a timeline of your work, and writes your standup and weekly report for you.

It runs only on your own computer (`127.0.0.1:4747`), and your entries never leave it unless you turn on the Claude API.

![Daily Log in light mode](docs/screenshot-light.png)

<details>
<summary>Dark mode</summary>

![Daily Log in dark mode](docs/screenshot-dark.png)

</details>

> The screenshots show made-up demo entries.

## What it does

- **Reads free-text notes.** "Deployed basic-auth config to Agent preprod SAN and NE, Postman 200 ok" becomes a record with category `deploy`, env `preprod`, CMS `Agent`, regions `SAN`, `NE` and status `done`. Hinglish works too ("kal", "aaj").
- **Lets you check before saving.** Each parsed task appears as an editable card, so nothing goes into the log until you confirm it.
- **Shows your work at a glance.** You get a daily timeline, category filters, 7-day stats, a 20-week activity heatmap and a weekday streak.
- **Answers questions with a tool-using agent.** Ask "When was my last prod deploy, and is anything still blocked?" and Claude searches your log, pulls stats and checks open items in several steps, then answers. The page shows each tool call it made ("How Claude got there").
- **Writes your updates.** One click gives you a standup (yesterday, today, blockers) or a weekly report for your manager.
- **Measured, not guessed.** An eval set of 60 hand-labelled notes scores the parsers field by field (see [Evaluation](#evaluation)).
- **Works with coding agents.** A Claude Code skill (`/daily-log`) lets an agent log the work it just finished with you.
- **Keeps secrets out.** Passwords, tokens and API keys typed by mistake are replaced with `[redacted]` before anything is stored or sent.

## How the agent works

```mermaid
flowchart LR
    Q["Question in the Ask box"] --> L{"Agent loop<br/>(agent.py, max 8 turns)"}
    L -- "tool_use" --> T["Tools over the log<br/>search_entries · get_stats<br/>list_open_items · get_day<br/>propose_entries"]
    T -- "tool_result" --> L
    L -- "final answer" --> A["Answer + step trace<br/>shown in the page"]
    T -. "propose_entries" .-> D["Draft cards<br/>(user confirms)"]
    D --> S["store.py<br/>validate · redact · save"]
```

**The agent (Ask box).** `agent.py` runs a tool-use loop on the Claude Messages API (`claude-opus-5-5` by default):

1. Claude gets the question, today's date and five tools. It decides which to call, and can call several at once.
2. The server runs the tools against the local log and sends all results back in one message. A failing tool returns an error result, so the model can recover instead of crashing.
3. This repeats until Claude answers, with a hard cap of 8 turns. Refusals and cut-off answers are handled, and if the model declines, the API's server-side fallback retries on another model.
4. The page shows the answer plus the trace of tool calls, so you can see how it got there.

**Guardrails.**
- All tool schemas are `strict` (no extra or missing fields), and filters are enums, so the model can only ask for valid categories, environments and statuses.
- The agent can read the log but never writes to it. `propose_entries` only creates draft cards that you review and save yourself.
- Secrets are redacted before anything is sent to Claude or saved.

**Note parsing.** With Claude on, `parse_note` uses structured outputs (a JSON schema) with `claude-haiku-5-5`, so the reply is always valid JSON in the right shape. Without Claude, `reader.py` handles it: a rule-based reader that scores keyword patterns to pick a category and pulls out environment, CMS, region, ticket IDs, status, dates and times.

**Other agents.** `log.py` is a small CLI (`add`, `list`, `delete`). The Claude Code skill in `claude-skill/SKILL.md` teaches a coding agent when to log work and to ask before adding anything.

**Stack:** Python with the official `anthropic` SDK (optional; the app runs fully offline without it), the standard-library HTTP server, a single-page HTML/CSS/JavaScript front end, and `unittest`.

## Evaluation

`evals/cases.jsonl` holds 60 work notes written and labelled by hand, including Hinglish, multi-task notes and ambiguous cases. `evals/run_eval.py` runs a parser over them and scores 7 fields per entry: category, env, CMS, region, tickets, status and date.

| Parser | Field accuracy | Entries fully right | Category | Env / CMS / region / tickets / date | Status |
|---|---|---|---|---|---|
| Offline rules (`reader.py`) | 94.9% | 64.5% | 67.7% | 100% | 96.8% |
| Claude (`claude-haiku-5-5`) | run `python evals/run_eval.py --parser claude` | | | | |

The rules are reliable for tags but weak on category: "deployed basic-auth config" counts as config, and "Raised PR for release/3-3-0" counts as deploy. Picking the category is where an LLM should help most, and the eval measures exactly that. Every run is added to `evals/results.md`, and each miss is saved for error analysis.

```
python evals/run_eval.py                   # offline baseline, free
python evals/run_eval.py --parser claude   # 60 small API calls on Haiku
```

## Tests

```
python -m unittest discover -s tests
```

These 12 tests cover the agent loop with a scripted fake Claude (tool calls, parallel results, tool errors, step cap, refusals, drafts never saved), the tools themselves and the offline reader. They need no network or API key.

## Start

Double-click `start.bat`, or the **Daily Log** shortcut on your Desktop. It finds Python, starts the server and opens http://127.0.0.1:4747 in Chrome. To stop the app, close the black window.

```
python server.py            # or start it by hand
```

## Turn on Claude (optional)

```
py -m pip install -r requirements.txt
```

Then set `ANTHROPIC_API_KEY` in your user environment and start the app again. Notes, standups and reports are then written by Claude, and the Ask box becomes the agent. Models: `DAILYLOG_MODEL` (notes and reports, default `claude-haiku-5-5`) and `DAILYLOG_AGENT_MODEL` (Ask box, default `claude-opus-5-5`). To use a different port, set `DAILYLOG_PORT`.

## Use from Claude Code

Copy `claude-skill/` into your Claude Code skills folder as `daily-log`. In any session you can then use:

```
/daily-log deployed release 3.2.1 to Consumer UAT, PR 30620 merged
/daily-log standup
```

## Command line

```
python log.py list --days 7
python log.py add "{\"title\": \"Fixed cron job\", \"category\": \"cron\", \"env\": [\"prod\"]}"
python log.py delete <id>
```

## Data and privacy

- Everything is stored in `data/entries.json`. Back it up by copying that file.
- `data/` is in `.gitignore`, so your entries are never committed.
- Without an API key, nothing leaves your computer. With a key, the note text (already redacted), the entries needed for a report, and the tool results the agent asks for are sent to the Claude API.
