import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from school_lab.assignments import load_assignments
from school_lab.evaluation import check_split, metrics, select_threshold
from school_lab.similarity import compare, extract_features
from school_lab.similarity_search import iter_documents
from school_lab.sources import InMemorySource

DATA = Path(__file__).resolve().parents[1] / "data/lab2"


def read_rows(name: str) -> list[dict]:
    return [json.loads(line) for line in (DATA / name).read_text(encoding="utf-8").splitlines()]


class QualityTests(unittest.TestCase):
    def test_corpus_and_family_boundaries(self) -> None:
        rows = read_rows("corpus.jsonl") + read_rows("diagnostics.jsonl")
        docs = {r["submission_id"]: r for r in rows}
        pairs = read_rows("corpus_pairs.jsonl") + read_rows("additional_pairs.jsonl")
        self.assertEqual(len(docs), len(rows))
        self.assertGreaterEqual(len(docs), 30)
        self.assertGreaterEqual(len(pairs), 40)
        families = check_split(docs, pairs)
        self.assertEqual(set(families.values()), {"train", "validation", "test"})
        marked = [p for p in pairs if p["template_only"]]
        self.assertGreaterEqual(len(marked), 5)
        tasks = load_assignments(DATA / "assignments.json")
        for pair in marked:
            self.assertFalse(pair["derivation_relation"])
            for side in ("left_id", "right_id"):
                doc = docs[pair[side]]
                self.assertIn(tasks[doc["assignment_id"]].allowed_template, doc["source"].splitlines())
        with self.assertRaisesRegex(ValueError, "несколько частей"):
            check_split(docs, [pairs[0], dict(pairs[1], split="validation")])

    def test_threshold_uses_validation_only(self) -> None:
        rows = [{"split": "validation", "score": value, "derivation_relation": label}
                for value, label in [(0.8, True), (0.5, True), (0.1, False), (None, False)]]
        self.assertEqual(select_threshold(rows), 0.5)
        with self.assertRaises(ValueError):
            select_threshold(rows + [dict(rows[0], split="test")])

    def test_metrics_and_abstention(self) -> None:
        rows = [{"score": s, "derivation_relation": y}
                for s, y in [(1, True), (0.9, False), (0.2, True), (0, False), (None, True)]]
        report = metrics(rows, 0.5)
        self.assertEqual([report[k] for k in ("tp", "fp", "fn", "tn")], [1, 1, 1, 1])
        self.assertEqual(report["f1"], 0.5)
        self.assertEqual(report["undefined_rate"], 0.2)
        self.assertEqual(report["operational_recall"], 1 / 3)
        self.assertIsNone(metrics([], 1)["precision"])

    def test_cache_preserves_results_and_template_coordinates(self) -> None:
        rows = read_rows("corpus.jsonl")
        assignments = load_assignments(DATA / "assignments.json")
        assignments["other-task"] = replace(assignments["other-task"], allowed_template="")
        for method in ("token", "ast"):
            outputs = []
            calls = []
            for size in (0, 32):
                errors = []
                with patch("school_lab.similarity_search.extract_features", wraps=extract_features) as count:
                    with InMemorySource(rows).open() as stream:
                        docs = list(iter_documents(stream, assignments, method, True, errors, size))
                self.assertFalse(errors)
                calls.append(count.call_count)
                outputs.append([compare(docs[0].features, doc.features) for doc in docs])
                self.assertEqual(docs[0].features.template, ((1, 1),))
                self.assertEqual(docs[6].features.template, ())
            self.assertEqual(outputs[0], outputs[1])
            self.assertLess(calls[1], calls[0])
