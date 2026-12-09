"""The analyzer's contract: one call, at most one repair, and the rules the code enforces
whatever the model says. Assertions are on structure, never on wording."""
import json
import unittest

from adapters.share_intake import analyzer, contracts

MD = "# 对话\n\n### User\n\nCUHK 网申已经提交了。10 月 2 日前要交成绩单。在等 University endorsement。\n".encode()
SHA = "0" * 64


def p(ptype, title, explicitness="explicit_fact", recommended=True, confidence=0.9, **extra):
    return dict({"type": ptype, "title": title, "summary": title + "。", "importance": "high",
                 "explicitness": explicitness, "recommended": recommended, "confidence": confidence,
                 "evidence": "原文", "reason": "r"}, **extra)


class FakeChat:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, messages):
        self.calls.append(messages)
        reply = self.replies.pop(0)
        content = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
        return content, {"attempt_id": "deepseek:%d" % len(self.calls)}


FIXTURE_REPLY = {"proposals": [
    p("context_update", "CUHK 网申已提交", subject_key="cuhk_exchange", lifecycle="active"),
    p("task", "10 月 2 日前提交成绩单", explicitness="explicit_commitment", due="2026-10-02"),
    p("waiting", "等 University endorsement", explicitness="explicit_waiting", counterparty="University"),
    p("event", "10 月 14 日体检", explicitness="explicit_commitment",
      starts_at="2026-10-14T09:00:00+08:00", ends_at="2026-10-14T10:00:00+08:00"),
    p("task", "考虑 10 月去香港买手机", explicitness="tentative", recommended=True),  # model got it wrong
    p("event", "也许下周去旅行", explicitness="explicit_commitment"),                   # no time
    p("ignore", "举例：假如申请被拒", explicitness="hypothetical", recommended=True),
]}


class AnalyzerTest(unittest.TestCase):
    def run_analyzer(self, *replies):
        chat, usages = FakeChat(*replies), []
        result = analyzer.analyze(chat, MD, "si_0123456789abcdef", SHA, "2026-09-23", usages.append)
        return result, chat, usages

    def by_title(self, result):
        return {x["title"]: x for x in result["proposals"]}

    def test_structured_semantics(self):
        result, chat, usages = self.run_analyzer(FIXTURE_REPLY)
        got = self.by_title(result)
        self.assertEqual((len(chat.calls), len(usages)), (1, 1))
        self.assertEqual((got["CUHK 网申已提交"]["type"], got["CUHK 网申已提交"]["recommended"]), ("context_update", True))
        self.assertEqual((got["10 月 2 日前提交成绩单"]["type"], got["10 月 2 日前提交成绩单"]["due"]), ("task", "2026-10-02"))
        self.assertEqual(got["等 University endorsement"]["type"], "waiting")
        self.assertTrue(got["10 月 14 日体检"]["recommended"])
        # tentative never recommended, even when the model says so
        self.assertFalse(got["考虑 10 月去香港买手机"]["recommended"])
        # an event without a time cannot be written
        self.assertEqual((got["也许下周去旅行"]["applicable"], got["也许下周去旅行"]["recommended"]), (False, False))
        self.assertFalse(got["举例：假如申请被拒"]["recommended"])
        # order: deadlines/commitments, waiting, state change, ..., ignore last
        self.assertEqual([x["type"] for x in result["proposals"][:4]], ["task", "event", "waiting", "context_update"])
        self.assertEqual([x["recommended"] for x in result["proposals"]], [True] * 4 + [False] * 3)
        self.assertEqual(result["proposals"][-1]["type"], "ignore")
        self.assertEqual([x["proposal_id"] for x in result["proposals"]], ["p%d" % i for i in range(1, 8)])
        self.assertEqual(result["proposal_set_hash"], contracts.proposal_set_hash(result))
        # the model saw the snapshot's text and today's date
        self.assertIn("CUHK 网申已经提交了", chat.calls[0][1]["content"])
        self.assertIn("2026-09-23", chat.calls[0][1]["content"])

    def test_limits(self):
        many = {"proposals": [p("context_update", "事项 %d" % i, subject_key="k%d" % i, evidence="证" * 500)
                              for i in range(12)]}
        result, _, _ = self.run_analyzer(many)
        self.assertEqual((len(result["proposals"]), result["dropped_count"]), (8, 4))
        self.assertTrue(all(len(x["evidence"]) <= contracts.MAX_EVIDENCE for x in result["proposals"]))

    def test_zero_proposals_is_a_normal_result(self):
        result, _, _ = self.run_analyzer({"proposals": []})
        self.assertEqual(result["proposals"], [])

    def test_one_repair_then_give_up(self):
        result, chat, usages = self.run_analyzer("not json", FIXTURE_REPLY)
        self.assertEqual((len(chat.calls), len(usages), len(result["proposals"])), (2, 2, 7))
        with self.assertRaises(analyzer.AnalyzerError):
            self.run_analyzer("not json", {"items": []})
        with self.assertRaises(analyzer.AnalyzerError):
            self.run_analyzer({"proposals": [{"type": "memo"}]}, {"proposals": [{"type": "memo"}]})

    def test_unknown_type_or_explicitness_is_a_schema_error(self):
        for bad in ({"proposals": [p("note", "x")]}, {"proposals": [p("task", "x", explicitness="sure")]},
                    {"proposals": [p("task", "")]}, {"proposals": "none"}, []):
            with self.assertRaises(contracts.ProposalSchemaError):
                contracts.normalize(bad, "si_0123456789abcdef", SHA)

    def test_deepseek_client_never_echoes_the_body_and_records_usage(self):
        def post(url, headers, body, timeout):
            sent = json.loads(body)
            self.assertEqual((sent["model"], sent["response_format"]), ("deepseek-flash", {"type": "json_object"}))
            return 200, json.dumps({"id": "r1", "model": "deepseek-flash", "usage": {
                "prompt_tokens": 1000, "completion_tokens": 200, "prompt_cache_hit_tokens": 0},
                "choices": [{"message": {"content": "{\"proposals\": []}"}}]}).encode()
        chat = analyzer.DeepSeekChat("key", "deepseek-flash", post=post)
        content, usage = chat.complete([])
        self.assertEqual((usage["subsystem"], usage["provider"], usage["input_tokens"], usage["cost_status"]),
                         ("share_intake", "deepseek", 1000, "estimated"))
        chat = analyzer.DeepSeekChat("key", "m", post=lambda *a: (401, b'{"error": "secret detail"}'))
        with self.assertRaises(analyzer.AnalyzerError) as cm:
            chat.complete([])
        self.assertNotIn("secret", str(cm.exception))
        with self.assertRaises(ValueError):
            analyzer.DeepSeekChat("key", "")  # no guessed model id

    def test_openrouter_base_is_priced_as_openrouter(self):
        def post(url, headers, body, timeout):
            self.assertIn("provider", json.loads(body))
            return 200, json.dumps({"id": "gen-1", "model": "deepseek/deepseek-v4-flash", "usage": {
                "prompt_tokens": 1000, "completion_tokens": 200},
                "choices": [{"message": {"content": "{\"proposals\": []}"}}]}).encode()
        chat = analyzer.DeepSeekChat("key", "deepseek/deepseek-v4-flash", "https://openrouter.ai/api/v1", post=post)
        _, usage = chat.complete([])
        self.assertEqual(usage["provider"], "openrouter")
        self.assertIsNotNone(usage["cost_usd"])

    def test_deepseek_missing_response_id_gets_a_fresh_local_attempt_id(self):
        def post(url, headers, body, timeout):
            return 200, json.dumps({"id": "", "model": "deepseek-flash", "usage": {
                "prompt_tokens": 10, "completion_tokens": 1},
                "choices": [{"message": {"content": "{\"proposals\": []}"}}]}).encode()
        chat = analyzer.DeepSeekChat("key", "deepseek-flash", post=post)
        ids = [chat.complete([])[1]["attempt_id"] for _ in range(2)]
        self.assertTrue(all(i.startswith("deepseek:local:") for i in ids), ids)
        self.assertNotEqual(ids[0], ids[1])


if __name__ == "__main__":
    unittest.main()
