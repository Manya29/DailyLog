---
name: daily-log
description: Add entries to the user's personal Daily Log (local work journal at C:\Users\User\DailyLog) or read it back for a standup / weekly report. Use when the user types /daily-log, says "log this", "add to my daily log", "note this in my log", asks for their standup or weekly report from the log, or when a work task (deploy, PR, cron fix, config change, ticket) was just finished in this session and the user agrees to log it.
---

# Daily Log

The log is a local JSON file managed by `C:\Users\User\DailyLog\log.py`. It is personal and NOT in any repo: never copy it into a repository, never commit it, never send it to an external service.

## Adding entries

1. Turn the user's words (or the work just finished in this session) into one JSON object per distinct task:
   - `title`: short, past tense, max ~80 chars
   - `details`: useful facts (build number, Helm revision, pipeline id, what was verified). Never passwords, tokens, keys or usernames of service accounts.
   - `category`: one of `deploy, cron, ticket, pr, config, incident, meeting, learning, other`
   - `env`: subset of `dev, uat, preprod, prod` (VMs/clusters named "tst" are preprod)
   - `cms`: subset of `Agent, Consumer, 4Business`
   - `region`: subset of `SAN, NE`
   - `tickets`: ticket ids or PR refs like `"PR 30620"`
   - `status`: `done, in-progress, blocked, rolled-back`
   - `date` (YYYY-MM-DD, default today) and `time` (HH:MM, default now)
2. If the work was done in this session, show the user the entries in one short list and ask before adding (unless they already said "log it").
3. Add them in one call (a JSON array is fine):
   ```
   python "C:\Users\User\DailyLog\log.py" add '<json>'
   ```
   In PowerShell pass the JSON in single quotes; in Git Bash use a heredoc piped to `log.py add` (it reads stdin when no argument is given).
4. Confirm in one line what was logged. Reply in Hinglish, as the user prefers.

## Reading it back

- `python "C:\Users\User\DailyLog\log.py" list --days 7` prints entries as JSON.
- Standup: sections Yesterday (last logged working day before today), Today, Blockers (status blocked).
- Weekly report: one-line summary, then deployments grouped by CMS/env/region, tickets and PRs, config, incidents, open items.

## Viewing

The UI runs with `C:\Users\User\DailyLog\start.bat` at http://127.0.0.1:4747.
