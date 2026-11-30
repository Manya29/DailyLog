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
- **Writes your updates.** One click gives you a standup (yesterday, today, blockers) or a weekly report for your manager. You can also search or ask questions like "last prod deploy?".
- **Works with coding agents.** A Claude Code skill (`/daily-log`) lets an agent log the work it just finished with you.
- **Keeps secrets out.** Passwords, tokens and API keys typed by mistake are replaced with `[redacted]` before anything is stored or sent.

## How the agent works

```mermaid
flowchart LR
    N["Free-text note<br/>(browser or /daily-log)"] --> R{"Claude API key set?"}
    R -- yes --> C["Claude parses note<br/>into JSON task array"]
    R -- no / error --> O["Offline rule-based reader<br/>(regex scoring in the browser)"]
    C --> D["Editable draft cards<br/>(human in the loop)"]
    O --> D
    D --> S["store.py<br/>validate · normalise · redact"]
    S --> J[("data/entries.json<br/>local only")]
    J --> V["Timeline · stats · heatmap"]
    J --> W["Standup / weekly report / Q&A<br/>(Claude or offline templates)"]
    A["Claude Code session"] -- "log.py add" --> S
```

1. **Perception.** A note is split into one task per line. With an API key, `server.py` sends it to Claude with a schema-constrained prompt: allowed categories, environments, CMS names, regions, statuses and today's date. Claude returns a JSON array.
2. **Fallback.** If there's no key or the API call fails, an offline reader in the browser scores each line against keyword patterns to pick a category. It also pulls out environments, regions, ticket IDs (`ABC-123`, `PR 30620`), status, time and "yesterday". So the app always works, even offline.
3. **Human in the loop.** Parsed tasks are shown as drafts you can edit. Nothing is saved until you confirm it.
4. **Guardrails.** `store.py` checks every field against fixed lists, fills defaults, limits lengths and redacts secrets. It writes to disk atomically (temp file, then replace) behind a lock.
5. **Generation.** Standups, weekly reports and answers are written by Claude from your saved entries. Without a key, offline templates build them instead.
6. **Tool use by other agents.** `log.py` is a small CLI (`add`, `list`, `delete`). The Claude Code skill in `claude-skill/SKILL.md` teaches a coding agent when to log work, how to shape the JSON and to ask you before adding anything.

**Stack:** Python standard library only (`http.server`, `urllib`, no dependencies), plus a single-page HTML/CSS/JavaScript front end and the Anthropic Messages API.

## Start

Double-click `start.bat`, or the **Daily Log** shortcut on your Desktop. It finds Python, starts the server and opens http://127.0.0.1:4747 in Chrome. To stop the app, close the black window.

```
python server.py            # or start it by hand
```

## Turn on Claude (optional)

Set `ANTHROPIC_API_KEY` in your user environment, then start the app again. Notes, standups and reports are then written by Claude. The model defaults to `claude-haiku-5-5`; change it with `DAILYLOG_MODEL`. To use a different port, set `DAILYLOG_PORT`.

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
- Without an API key, nothing leaves your computer. With a key, the note text (already redacted) and the entries needed for a report are sent to the Claude API.
