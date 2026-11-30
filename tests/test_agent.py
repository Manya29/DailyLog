"""Tests for the agent loop, its tools and the offline reader. No network: Claude is replaced by a scripted fake.

Run:  python -m unittest discover -s tests
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent  # noqa: E402
import reader  # noqa: E402
import store  # noqa: E402


def text(t):
    return NS(type="text", text=t)


def tool_use(id_, name, input_):
    return NS(type="tool_use", id=id_, name=name, input=input_)


def reply(stop, *blocks):
    return NS(stop_reason=stop, content=list(blocks))


class FakeClaude:
    """Returns scripted replies in order and records every request."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kw):
        self.requests.append({**kw, "messages": list(kw["messages"])})
        return self.replies.pop(0)


class TempStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = store.DATA_DIR, store.DATA_FILE
        store.DATA_DIR = self.tmp.name
        store.DATA_FILE = os.path.join(self.tmp.name, "entries.json")
        for e in [
            {"date": "2026-11-27", "time": "10:00", "title": "Deployed Agent release 3.4", "category": "deploy", "env": ["prod"], "cms": ["Agent"]},
            {"date": "2026-11-28", "time": "11:00", "title": "Raised PR 30620", "category": "pr", "tickets": ["PR 30620"]},
            {"date": "2026-11-30", "time": "09:00", "title": "DB access for UAT", "category": "ticket", "status": "blocked"},
        ]:
            store.add_entry(e)

    def tearDown(self):
        store.DATA_DIR, store.DATA_FILE = self._old
        self.tmp.cleanup()


class AgentLoopTest(TempStore):
    def test_calls_tools_then_answers(self):
        fake = FakeClaude([
            reply("tool_use",
                  text("Checking prod deploys and open items."),
                  tool_use("t1", "search_entries", {"query": "", "date_from": "", "date_to": "", "category": "deploy",
                                                    "env": "prod", "cms": "", "status": "", "limit": 5}),
                  tool_use("t2", "list_open_items", {})),
            reply("end_turn", text("Last prod deploy: Agent release 3.4 on 27 Nov. One blocker: DB access for UAT.")),
        ])
        out = agent.run_agent("Last prod deploy, and anything blocked?", "2026-11-30", llm=fake)

        self.assertIn("27 Nov", out["text"])
        self.assertEqual([s["tool"] for s in out["steps"]], ["search_entries", "list_open_items"])
        self.assertEqual(out["steps"][0]["summary"], "1 matching entries")
        # Both tool results go back in ONE user message, matched by id.
        sent = fake.requests[1]["messages"]
        self.assertEqual(sent[-1]["role"], "user")
        self.assertEqual([r["tool_use_id"] for r in sent[-1]["content"]], ["t1", "t2"])
        found = json.loads(sent[-1]["content"][0]["content"])
        self.assertEqual(found["entries"][0]["title"], "Deployed Agent release 3.4")
        # The assistant turn is passed back unchanged, and today's date reaches the model.
        self.assertEqual(sent[1]["role"], "assistant")
        self.assertIn("2026-11-30", sent[0]["content"])

    def test_tool_error_goes_back_to_model(self):
        fake = FakeClaude([
            reply("tool_use", tool_use("t1", "no_such_tool", {})),
            reply("end_turn", text("Sorry, that didn't work.")),
        ])
        out = agent.run_agent("?", "2026-11-30", llm=fake)
        self.assertTrue(out["steps"][0]["error"])
        result = fake.requests[1]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])

    def test_propose_entries_drafts_but_never_saves(self):
        before = len(store.list_entries())
        entry = {"title": "Fixed cron, password: hunter2", "details": "", "category": "cron", "env": ["prod"], "cms": ["Consumer"],
                 "region": [], "tickets": [], "status": "done", "date": "2026-11-30", "time": "16:00"}
        fake = FakeClaude([
            reply("tool_use", tool_use("t1", "propose_entries", {"entries": [entry]})),
            reply("end_turn", text("Drafted 1 entry for you to check.")),
        ])
        out = agent.run_agent("log: fixed consumer prod cron at 4pm", "2026-11-30", llm=fake)
        self.assertEqual(len(out["drafts"]), 1)
        self.assertIn("[redacted]", out["drafts"][0]["title"])
        self.assertEqual(len(store.list_entries()), before)

    def test_stops_at_step_cap(self):
        loop = [reply("tool_use", tool_use(f"t{i}", "list_open_items", {})) for i in range(agent.MAX_STEPS)]
        out = agent.run_agent("?", "2026-11-30", llm=FakeClaude(loop))
        self.assertEqual(len(out["steps"]), agent.MAX_STEPS)
        self.assertIn("stopped after", out["text"])

    def test_refusal(self):
        out = agent.run_agent("?", "2026-11-30", llm=FakeClaude([reply("refusal")]))
        self.assertIn("declined", out["text"])

    def test_tool_schemas_are_strict(self):
        for t in agent.TOOLS:
            schema = t["input_schema"]
            self.assertTrue(t["strict"])
            self.assertFalse(schema["additionalProperties"])
            self.assertEqual(sorted(schema["required"]), sorted(schema["properties"]))


class OllamaLoopTest(TempStore):
    def test_local_model_calls_tools_then_answers(self):
        replies = [
            {"role": "assistant", "content": "", "tool_calls": [
                # Local models often send loose arguments: missing fields, wrong types, bad enum values.
                {"function": {"name": "search_entries", "arguments": {"query": "PR 30620", "limit": "5", "env": "staging"}}},
            ]},
            {"role": "assistant", "content": "You raised PR 30620 on 28 Nov."},
        ]
        sent = []

        def chat(payload):
            sent.append({**payload, "messages": list(payload["messages"])})
            return replies.pop(0)

        out = agent.run_agent_ollama("When did I raise PR 30620?", "2026-11-30", chat=chat)
        self.assertEqual(out["text"], "You raised PR 30620 on 28 Nov.")
        self.assertEqual(out["steps"][0]["summary"], "1 matching entries")
        self.assertEqual(out["steps"][0]["input"]["env"], "")  # invalid enum blanked, not passed through
        self.assertEqual(out["steps"][0]["input"]["limit"], 5)
        tool_msg = sent[1]["messages"][-1]
        self.assertEqual((tool_msg["role"], tool_msg["tool_name"]), ("tool", "search_entries"))
        self.assertEqual(sent[0]["tools"][0]["function"]["name"], "search_entries")

    def test_clean_entry_fixes_loose_output(self):
        e = agent.clean_entry({"title": "x", "category": "deployment", "env": "PROD", "cms": ["agent", "Foo"],
                               "region": ["san"], "status": "finished", "extra": 1}, "2026-11-30")
        self.assertEqual((e["category"], e["env"], e["cms"], e["region"], e["status"], e["date"]),
                         ("other", ["prod"], ["Agent"], ["SAN"], "done", "2026-11-30"))
        self.assertNotIn("extra", e)


class HybridTest(unittest.TestCase):
    def test_model_category_rules_tags(self):
        model = [{"title": "Deployed config to Agent preprod", "details": "", "category": "deploy", "status": "blocked",
                  "env": ["dev", "uat"], "cms": [], "region": [], "tickets": [], "date": "2026-11-30", "time": ""}]
        rules = reader.read_note("Deployed basic-auth config to Agent preprod SAN", "2026-11-30")
        [e] = agent.merge_with_rules(model, rules)
        self.assertEqual((e["category"], e["title"]), ("deploy", "Deployed config to Agent preprod"))  # from the model
        self.assertEqual((e["status"], e["env"], e["cms"], e["region"]), ("done", ["preprod"], ["Agent"], ["SAN"]))  # rules

    def test_different_split_keeps_model(self):
        model = [{"title": "a"}, {"title": "b"}]
        self.assertIs(agent.merge_with_rules(model, [{"title": "a b"}]), model)


class ToolsTest(TempStore):
    def test_stats(self):
        s = agent.tool_get_stats("2026-11-27", "2026-11-30")
        self.assertEqual((s["entries"], s["deployments"], s["prod_changes"]), (3, 1, 1))

    def test_search_words_and_filters(self):
        self.assertEqual(agent.tool_search_entries("pr 30620", "", "", "", "", "", "", 10)["total_matches"], 1)
        self.assertEqual(agent.tool_search_entries("", "2026-11-29", "", "", "", "", "", 10)["total_matches"], 1)

    def test_day(self):
        self.assertEqual(len(agent.tool_get_day("2026-11-28")["entries"]), 1)


class ReaderTest(unittest.TestCase):
    def test_reads_a_line(self):
        [e] = reader.read_note("Deployed build 482 to Agent preprod SAN and NE", "2026-11-30")
        self.assertEqual((e["category"], e["env"], e["cms"], e["region"]), ("deploy", ["preprod"], ["Agent"], ["SAN", "NE"]))

    def test_splits_and_dates(self):
        es = reader.read_note("kal Consumer dev pe helm upgrade kiya\nRaised PR 30620 for 4Business", "2026-11-30")
        self.assertEqual(es[0]["date"], "2026-11-29")
        self.assertEqual(es[1]["tickets"], ["PR 30620"])

    def test_keeps_leading_4business(self):
        [e] = reader.read_note("4Business dev deploy done", "2026-11-30")
        self.assertTrue(e["title"].startswith("4Business"))


if __name__ == "__main__":
    unittest.main()
