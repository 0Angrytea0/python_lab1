import copy
import json
import unittest
from dataclasses import asdict, FrozenInstanceError
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from school_lab.errors import SubmissionError
from school_lab.hashing import submission_hash
from school_lab.importing import import_source
from school_lab.parsing import decode_json, parse_submission
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.services import SubmissionService
from school_lab.sources import InMemorySource, JSONLSource, StringIOSource

DATA = Path(__file__).resolve().parents[1] / "data"


def example() -> dict:
    return json.loads((DATA / "submissions.jsonl").read_text(encoding="utf-8").splitlines()[0])


class ParsingTests(unittest.TestCase):
    def test_valid_and_unchanged(self):
        raw = example(); before = copy.deepcopy(raw)
        value = parse_submission(raw)
        self.assertEqual(asdict(value), before)
        self.assertEqual(raw, before)
        with self.assertRaises(FrozenInstanceError):
            value.text = "change"
        with self.assertRaises(FrozenInstanceError):
            value.ai_declaration.used = True

    def test_invalid_submission_cases(self):
        rows = (DATA / "invalid_submissions.jsonl").read_text(encoding="utf-8").splitlines()
        expected = [("schema_error", "schema_version"), ("unsupported_version", "schema_version"),
                    ("schema_error", "code"), ("schema_error", "submitted_at"),
                    ("schema_error", "student_id"), ("schema_error", "unknown"),
                    ("schema_error", "text/code"), ("schema_error", "ai_declaration")]
        for line, (code, field) in zip(rows, expected, strict=True):
            with self.subTest(field=field, code=code):
                raw = json.loads(line); before = copy.deepcopy(raw)
                with self.assertRaises(SubmissionError) as caught:
                    parse_submission(raw)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.field, field)
                self.assertEqual(set(caught.exception.to_dict()), {"code", "field", "message"})
                self.assertEqual(raw, before)

    def test_missing_nested_unknown_and_types(self):
        cases = []
        for field, value in [("student_id", 1), ("text", None), ("template_id", " "),
                             ("submitted_at", "bad-date"), ("ai_declaration", [])]:
            raw = example(); raw[field] = value
            cases.append((raw, field))
        raw = example(); del raw["student_id"]
        cases.append((raw, "student_id"))
        for key, value in [("used", "false"), ("verified_by_student", 1), ("typo", False), ("tool", " ")]:
            raw = example(); raw["ai_declaration"][key] = value
            cases.append((raw, "ai_declaration." + key))
        raw = example(); del raw["ai_declaration"]["purpose"]
        cases.append((raw, "ai_declaration.purpose"))
        for raw in [None, [], 42, {1: "bad"}]:
            cases.append((raw, "submission"))
        for raw, field in cases:
            before = copy.deepcopy(raw)
            with self.subTest(field=field, raw=raw):
                with self.assertRaises(SubmissionError) as caught:
                    parse_submission(raw)
                self.assertEqual(caught.exception.code, "schema_error")
                self.assertEqual(caught.exception.field, field)
                self.assertTrue(caught.exception.message)
                self.assertEqual(raw, before)

    def test_invalid_unicode_is_rejected_before_hashing(self):
        for field in ("submission_id", "text", "code", "template_id"):
            raw = example(); raw[field] = "\ud800"
            before = copy.deepcopy(raw)
            with self.subTest(field=field), self.assertRaises(SubmissionError) as caught:
                parse_submission(raw)
            self.assertEqual((caught.exception.code, caught.exception.field), ("schema_error", field))
            self.assertEqual(raw, before)
        raw = example(); raw["\ud800"] = "extra"
        with self.assertRaises(SubmissionError) as caught:
            parse_submission(raw)
        self.assertEqual(caught.exception.field, "submission")
        for text in ('{"\\ud800": 1}', '{"\\ud800": 1, "\\ud800": 2}'):
            with self.subTest(text=text), self.assertRaises(SubmissionError):
                decode_json(text)

    def test_unicode_scalar_values_are_preserved(self):
        raw = example(); raw["text"] = "Пояснение \U0001f600"
        decoded = decode_json(json.dumps(raw, ensure_ascii=True))
        value = parse_submission(decoded)
        self.assertEqual(value.text, raw["text"])
        self.assertEqual(len(submission_hash(value)), 64)

    def test_time_and_original_lines(self):
        raw = example(); raw.update(submitted_at="2026-09-01T07:01:00Z", text="\n a \n", code="")
        value = parse_submission(raw)
        self.assertEqual(value.text, raw["text"])
        self.assertEqual(value.submitted_at, raw["submitted_at"])
        raw["submitted_at"] = "2026-09-01"
        with self.assertRaises(SubmissionError): parse_submission(raw)

    def test_strict_json(self):
        for text in ['{broken', '{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}', '{"a":-Infinity}', '']:
            with self.subTest(text=text), self.assertRaises(SubmissionError) as caught:
                decode_json(text)
            self.assertEqual(caught.exception.code, "invalid_json")

    def test_hash_policy(self):
        raw = example(); original = submission_hash(parse_submission(raw))
        self.assertEqual(original, submission_hash(parse_submission(dict(reversed(list(raw.items()))))))
        for key, value in [("code", raw["code"] + "\n"), ("student_id", "student-other"),
                           ("submitted_at", "2026-09-01T07:01:00Z")]:
            changed = copy.deepcopy(raw); changed[key] = value
            with self.subTest(key=key): self.assertNotEqual(original, submission_hash(parse_submission(changed)))


class AcceptanceTests(unittest.TestCase):
    def test_duplicate_returns_original_and_conflict_does_not_overwrite(self):
        raw = example(); repo = InMemorySubmissionRepository(); service = SubmissionService(repo)
        first = service.accept(raw); duplicate = service.accept(copy.deepcopy(raw))
        self.assertEqual(first.status, "accepted")
        self.assertEqual(duplicate.status, "duplicate")
        self.assertIs(duplicate.submission, first.submission)
        raw["text"] += " changed"
        with self.assertRaises(SubmissionError) as caught: service.accept(raw)
        self.assertEqual(caught.exception.code, "conflict")
        self.assertEqual(len(repo), 1)
        self.assertIs(repo.get(first.submission_id), first.submission)
        raw["submission_id"] = "new-version"
        self.assertEqual(service.accept(raw).status, "accepted")
        self.assertEqual(len(repo), 2)

    def test_invalid_never_saved(self):
        repo = InMemorySubmissionRepository(); service = SubmissionService(repo)
        raw = example(); raw["student_id"] = ""
        with self.assertRaises(SubmissionError): service.accept(raw)
        self.assertEqual(len(repo), 0)

    def test_new_code_version_preserves_both_submissions(self):
        raw = example(); before = copy.deepcopy(raw)
        repo = InMemorySubmissionRepository(); service = SubmissionService(repo)
        first = service.accept(raw)
        changed = copy.deepcopy(raw); changed["code"] += "\nprint('new version')\n"
        with self.assertRaises(SubmissionError) as caught:
            service.accept(changed)
        self.assertEqual(caught.exception.code, "conflict")
        changed["submission_id"] = "new-code-version"
        second = service.accept(changed)
        self.assertEqual(second.status, "accepted")
        self.assertEqual(len(repo), 2)
        self.assertIs(repo.get(first.submission_id), first.submission)
        self.assertIs(repo.get(second.submission_id), second.submission)
        self.assertEqual(asdict(first.submission), before)
        self.assertEqual(asdict(second.submission), changed)
        self.assertNotEqual(first.content_hash, second.content_hash)
        self.assertEqual(raw, before)

    def test_mixed_jsonl_continues(self):
        repo = InMemorySubmissionRepository(); source = JSONLSource(DATA / "mixed.jsonl")
        summary = import_source(source, SubmissionService(repo))
        self.assertEqual(summary.accepted, ["sub-001", "sub-002"])
        self.assertEqual(summary.duplicate, ["sub-001"])
        self.assertEqual([e["line_no"] for e in summary.errors], [2, 4, 5])
        self.assertEqual([e["code"] for e in summary.errors], ["invalid_json", "conflict", "schema_error"])
        self.assertTrue(source.last_closed)
        self.assertEqual(len(repo), 2)


class SourceContractTests(unittest.TestCase):
    def test_common_contract_for_both_sources(self):
        values = [json.loads(line) for line in (DATA / "submissions.jsonl").read_text(encoding="utf-8").splitlines()]
        self.stream = StringIO((DATA / "submissions.jsonl").read_text(encoding="utf-8"))
        self.addCleanup(self.stream.close)
        for source in [InMemorySource(values), JSONLSource(DATA / "submissions.jsonl"), StringIOSource(self.stream)]:
            with self.subTest(source=type(source).__name__):
                for _ in range(2):
                    with source.open() as records: loaded = list(records)
                    self.assertEqual([r.raw for r in loaded], values)
                    self.assertEqual([r.line_no for r in loaded], list(range(1, 13)))
                    self.assertTrue(all(r.error is None for r in loaded))
                    summary = import_source(source, SubmissionService(InMemorySubmissionRepository()))
                    self.assertEqual(len(summary.accepted), 12)
                    self.assertFalse(summary.errors)

    def test_memory_source_isolation(self):
        raw = example(); source = InMemorySource([raw]); raw["ai_declaration"]["used"] = True
        with source.open() as records:
            loaded = next(records).raw
            self.assertFalse(loaded["ai_declaration"]["used"])
            loaded["ai_declaration"]["used"] = True
        with source.open() as records: self.assertFalse(next(records).raw["ai_declaration"]["used"])

    def test_stringio_owner_and_position_after_completion_break_and_error(self):
        for mode in ("normal", "break", "exception"):
            with self.subTest(mode=mode), StringIO(json.dumps(example()) + "\n") as stream:
                stream.seek(5); source = StringIOSource(stream)
                for _ in range(2):
                    try:
                        with source.open() as records:
                            for record in records:
                                self.assertEqual(record.line_no, 1)
                                if mode == "break": break
                                if mode == "exception": raise RuntimeError("consumer failed")
                    except RuntimeError:
                        if mode != "exception": raise
                    self.assertFalse(stream.closed)
                    self.assertEqual(stream.tell(), 5)
                    self.assertEqual(stream.getvalue(), json.dumps(example()) + "\n")
                with self.assertRaises(StopIteration): next(records)
            self.assertTrue(stream.closed)

    def test_bad_numeric_and_unicode_records_do_not_stop_sources(self):
        first = example(); second = copy.deepcopy(first); second["submission_id"] = "after-errors"
        bad_unicode = copy.deepcopy(first); bad_unicode["text"] = "\ud800"
        lines = [json.dumps(first), '{"value":' + "9" * 5000 + '}',
                 json.dumps(bad_unicode), '{"\\ud800": 1, "\\ud800": 2}', json.dumps(second)]
        content = "\n".join(lines) + "\n"
        with TemporaryDirectory() as folder, StringIO(content) as stream:
            path = Path(folder) / "input.jsonl"; path.write_text(content, encoding="utf-8")
            for source in (JSONLSource(path), StringIOSource(stream)):
                repo = InMemorySubmissionRepository()
                with self.subTest(source=type(source).__name__):
                    result = import_source(source, SubmissionService(repo))
                    self.assertEqual(result.accepted, [first["submission_id"], "after-errors"])
                    self.assertEqual([e["line_no"] for e in result.errors], [2, 3, 4])
                    self.assertEqual([e["code"] for e in result.errors],
                                     ["invalid_json", "schema_error", "schema_error"])
                    self.assertEqual(len(repo), 2)

    def test_stringio_line_limit_keeps_physical_numbers(self):
        with StringIO('"' + 'x' * 80 + '"\n{}\n') as stream:
            with StringIOSource(stream, max_line_chars=20).open() as records: loaded = list(records)
            self.assertEqual([r.line_no for r in loaded], [1, 2])
            self.assertEqual(loaded[0].error.code, "input_limit")
            self.assertEqual(loaded[1].raw, {})

    def test_file_closed_after_break_and_exception(self):
        for fail in [False, True]:
            source = JSONLSource(DATA / "submissions.jsonl")
            try:
                with source.open() as records:
                    for _ in records:
                        if fail: raise RuntimeError("consumer failed")
                        break
            except RuntimeError:
                pass
            self.assertTrue(source.last_closed)
            with self.assertRaises(ValueError): next(records)

    def test_blank_line_and_null_are_reported(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "input.jsonl"
            path.write_text("\nnull\n" + json.dumps(example()) + "\n", encoding="utf-8")
            result = import_source(JSONLSource(path), SubmissionService(InMemorySubmissionRepository()))
            self.assertEqual([e["line_no"] for e in result.errors], [1, 2])
            self.assertEqual(len(result.accepted), 1)

    def test_oversized_line_skipped_without_losing_next(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "long.jsonl"
            path.write_text('"' + 'x' * 80 + '"\n{}\n', encoding="utf-8")
            with JSONLSource(path, max_line_chars=20).open() as records: loaded = list(records)
            self.assertEqual([r.line_no for r in loaded], [1, 2])
            self.assertEqual(loaded[0].error.code, "input_limit")
            self.assertEqual(loaded[1].raw, {})
