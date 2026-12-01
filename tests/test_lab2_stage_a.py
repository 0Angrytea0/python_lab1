import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from school_lab.assignments import load_assignments
from school_lab.cli import main
from school_lab.similarity import Features, compare, extract_features
from school_lab.similarity_search import iter_documents, search
from school_lab.sources import InMemorySource

DATA = Path(__file__).resolve().parents[1] / "data"
LECTURE = DATA / "lab2" / "lecture.jsonl"
ASSIGNMENTS = DATA / "lab2" / "assignments.json"
ROWS = {row["submission_id"]: row for row in map(json.loads, LECTURE.read_text(encoding="utf-8").splitlines())}
TEMPLATE = load_assignments(ASSIGNMENTS)["squares"].allowed_template


def features(sid: str, method: str = "token") -> Features:
    return extract_features(ROWS[sid]["source"], TEMPLATE, method)


class SimilarityTests(unittest.TestCase):
    def test_exact_copy_and_formatting(self) -> None:
        for method in ("token", "ast"):
            for sid in ("s1", "s2"):
                with self.subTest(method=method, sid=sid):
                    match = compare(features("s1", method), features(sid, method))
                    self.assertEqual(match.score, 1)
                    self.assertEqual(match.left_template, ((1, 1),))
                    self.assertTrue(match.evidence)
                    for item in match.evidence:
                        for (start, end), key in [(item.left_lines, "s1"), (item.right_lines, sid)]:
                            self.assertLessEqual(2, start)
                            self.assertLessEqual(start, end)
                            self.assertLessEqual(end, len(ROWS[key]["source"].splitlines()))

    def test_renaming_and_independent_solution(self) -> None:
        self.assertLess(compare(features("s1"), features("s3")).score, 1)
        self.assertLess(compare(features("s1"), features("s4")).score, 1)
        self.assertEqual(compare(features("s1", "ast"), features("s3", "ast")).score, 1)
        unsupported = compare(features("s1", "ast"), features("s4", "ast"))
        self.assertEqual(unsupported.status, "unsupported_ast")
        self.assertIsNone(unsupported.score)
        self.assertTrue(unsupported.reason)

    def test_names_are_numbered_in_source_order(self) -> None:
        code = "def solve(b, a):\n    c = a - b\n    return c"
        result = extract_features(code, "", "ast")
        tree = next(key[0] for key in result.locations if key[0].startswith("FunctionDef"))
        self.assertIn("BinOp(left=Name(id='@1'", tree)
        self.assertIn("right=Name(id='@0'", tree)
        self.assertIn("targets=[Name(id='@2'", tree)

    def test_template_cannot_join_separated_tokens(self) -> None:
        before, after = "left = 1", "right = 2"
        block = TEMPLATE + "\n" + TEMPLATE
        result = extract_features("\n".join((before, block, after)), block, "token")
        self.assertEqual(result.template, ((2, 3),))
        self.assertEqual(set(result.locations.values()), {(1, 1), (4, 4)})

    def test_empty_union_and_invalid_source(self) -> None:
        for method in ("token", "ast"):
            empty = extract_features(TEMPLATE, TEMPLATE, method)
            blank = extract_features("", TEMPLATE, method)
            self.assertEqual(compare(empty, blank).status, "insufficient_data")
            self.assertIsNone(compare(blank, blank).score)
            self.assertEqual(compare(empty, features("s1", method)).score, 0)
            invalid = extract_features("def broken(:", TEMPLATE, method)
            result = compare(invalid, empty)
            self.assertEqual(result.status, "invalid_source")
            self.assertIsNone(result.score)
            self.assertTrue(result.reason)

    def test_changed_operator_changes_structure(self) -> None:
        code = ROWS["s1"]["source"]
        changed = code.replace(">= 0", "<= 0")
        self.assertLess(compare(features("s1", "ast"), extract_features(changed, TEMPLATE, "ast")).score, 1)

    def test_query_filters_and_stable_order(self) -> None:
        result = search(LECTURE, ASSIGNMENTS, "s1", 50, lecture=True)
        self.assertEqual(result["indexed"], 25)
        self.assertEqual(result["same_student_versions"], ["s6"])
        self.assertEqual(result["eligible"], 22)
        top = result["top"]
        self.assertTrue({"s1", "s6", "s7"}.isdisjoint(x["right_id"] for x in top))
        self.assertEqual(top, sorted(top, key=lambda x: (-x["score"], x["right_id"])))
        self.assertEqual(search(LECTURE, ASSIGNMENTS, "s1", 1, lecture=True)["top"], top[:1])

    def test_iterator_is_lazy_and_preserves_first_version(self) -> None:
        first = ROWS["s1"]
        records = InMemorySource([first, first, dict(first, source=""), {}, ROWS["s2"]])
        errors = []
        with records.open() as stream:
            documents = iter_documents(stream, load_assignments(ASSIGNMENTS), "token", True, errors)
            self.assertEqual(next(documents).submission_id, "s1")
            self.assertEqual(errors, [])
            self.assertEqual([x.submission_id for x in documents], ["s2"])
        self.assertEqual([(x["line_no"], x["code"]) for x in errors], [(3, "conflict"), (4, "schema_error")])

    def test_lecture_pairs_keep_families_together(self) -> None:
        families = {}
        pairs = set()
        for line in (LECTURE.parent / "lecture_pairs.jsonl").read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            a, b = ROWS[row["left_id"]], ROWS[row["right_id"]]
            self.assertEqual(a["assignment_id"], b["assignment_id"])
            self.assertNotEqual(a["student_id"], b["student_id"])
            self.assertEqual(row["derivation_relation"], a["family_id"] == b["family_id"])
            for doc in (a, b):
                self.assertEqual(families.setdefault(doc["family_id"], row["split"]), row["split"])
            pair = frozenset((a["submission_id"], b["submission_id"]))
            self.assertNotIn(pair, pairs)
            pairs.add(pair)
        self.assertEqual(len(pairs), 45)

    def test_cli_with_first_lab_corpus(self) -> None:
        output = StringIO()
        with redirect_stdout(output):
            status = main(["compare", str(DATA / "submissions.jsonl"), "--assignments",
                           str(DATA / "assignments.json"), "--query", "sub-001", "--top", "1"])
        self.assertEqual(status, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["top"][0]["right_id"], "sub-002")
        self.assertEqual(result["top"][0]["score"], 1)
        self.assertIn("sub-012", result["same_student_versions"])
        self.assertIn("sub-008", [x["right_id"] for x in result["undefined"]])
