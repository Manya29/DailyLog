# Daily Log

Personal work journal. Runs only on this laptop (127.0.0.1:4747). Your entries (`data/`) are never committed to git.

## Start
Double-click `start.bat`. Your browser opens at http://127.0.0.1:4747. Close the black window to stop it.

## Use
- Type what you did, one task per line, then **Read my note** (Ctrl+Enter).
  It picks out category, env (dev/uat/preprod/prod), CMS (Agent/Consumer/4Business), region (SAN/NE),
  tickets/PRs and status. Check the card, then **Save to log**.
- Timeline per day, filters, 7-day stats, 20-week heatmap (click a square to open that day).
- Assistant: **Standup update**, **Weekly report**, search/ask, Copy.

## AI
- Without a key: built-in offline reader and report templates (works fully).
- With a key: set `ANTHROPIC_API_KEY` in your user environment, then start again. Claude then reads notes,
  writes standups/reports and answers questions. Model can be changed with `DAILYLOG_MODEL`.
- From Claude Code (any session): `/daily-log <what you did>` adds entries; `/daily-log standup` writes your standup.

## Data
- Everything is in `data\entries.json`. Back it up by copying that file.
- Passwords/tokens typed by mistake are replaced with `[redacted]` before saving.

## Command line
```
python log.py list --days 7
python log.py add "{\"title\": \"Fixed cron job\", \"category\": \"cron\", \"env\": [\"prod\"]}"
python log.py delete <id>
```
