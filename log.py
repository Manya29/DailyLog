"""Command line for Daily Log (used by you and by the Claude Code /daily-log skill).

  python log.py add '{"title": "...", "category": "deploy", "env": ["preprod"]}'
  python log.py list [--days 7]
  python log.py delete <id>
"""
import json
import sys
from datetime import date, timedelta

import store


def main(argv):
    if len(argv) < 2 or argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv[1]
    if cmd == "add":
        raw = argv[2] if len(argv) > 2 else sys.stdin.read()
        data = json.loads(raw)
        items = data if isinstance(data, list) else [data]
        for item in items:
            item.setdefault("source", "claude-code")
            e = store.add_entry(item)
            print(f"added {e['id']}  {e['date']} {e['time']}  [{e['category']}] {e['title']}")
        return 0
    if cmd == "list":
        days = 7
        if "--days" in argv:
            days = int(argv[argv.index("--days") + 1])
        since = (date.today() - timedelta(days=days - 1)).isoformat()
        rows = [e for e in store.list_entries() if e["date"] >= since]
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if cmd == "delete" and len(argv) > 2:
        print("deleted" if store.delete_entry(argv[2]) else "not found")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(sys.argv))
