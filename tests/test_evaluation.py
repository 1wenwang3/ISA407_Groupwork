import unittest

from nlp_core.评估指标 import evaluate


class EvaluationTest(unittest.TestCase):
    def test_partial_and_paired(self):
        base = {"text": "甲乙丙丁", "pair_id": "demo"}
        early = dict(base, completed_episode=0, gold_spans=[{"start": 1, "end": 3}],
                     hidden_spans=[{"start": 2, "end": 4}])
        late = dict(base, completed_episode=1, gold_spans=[], hidden_spans=[])
        scores = evaluate([early, late])
        self.assertEqual(scores["missed_chars"], 1)
        self.assertEqual(scores["wrongly_hidden_chars"], 1)
        self.assertEqual(scores["f1"], 0.5)
        self.assertEqual(scores["safe_char_retention"], 5 / 6)
        self.assertEqual(scores["pair_accuracy"], 0)
        early["hidden_spans"] = early["gold_spans"]
        self.assertEqual(evaluate([early, late])["pair_accuracy"], 1)

    def test_safe_only_and_incomplete_pair(self):
        row = {"text": "甲", "completed_episode": 0, "gold_spans": [], "hidden_spans": []}
        self.assertIsNone(evaluate([row])["f1"])
        with self.assertRaises(ValueError):
            evaluate([dict(row, pair_id="missing")])
