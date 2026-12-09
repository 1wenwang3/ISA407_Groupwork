"""Offline integration check with real retrieval and fixed chat replies."""
import json
import unittest
from unittest.mock import patch

from nlp_core import system1, system2
from nlp_core.事件检索 import EventRetriever


class ProgressSystemsTest(unittest.TestCase):
    def test_same_prompt_different_evidence(self):
        retriever = EventRetriever()
        event = next(e for e in retriever.events if e["event_id"] == "E0101")
        quote = event["event_description"]
        text = "事件记录：" + quote
        candidates = retriever.search(text)
        self.assertIn(event["event_id"], [e["event_id"] for e in candidates])
        spans = [{"event_id": event["event_id"], "quote": quote, "occurrence": 1}]
        prompts = set()
        for system, evidence in [(system1, retriever.events), (system2, candidates)]:
            for progress, predicted in [(0, spans), (1, [])]:
                with patch("nlp_core.进度条件判别.request_spans",
                           return_value=json.dumps({"spans": predicted})) as chat:
                    result = system.analyze(text, progress, evidence)
                prompt, payload = chat.call_args.args
                prompts.add(prompt)
                self.assertEqual(payload["completed_episode"], progress)
                self.assertEqual([e["event_id"] for e in payload["events"]],
                                 [e["event_id"] for e in evidence])
                self.assertTrue(all(set(e) == set(event) for e in payload["events"]))
                expected = "事件记录：[剧透已遮盖]" if progress == 0 else text
                self.assertEqual(result["masked_text"], expected)
        self.assertEqual(len(candidates), 3)
        self.assertEqual(len(prompts), 1)
