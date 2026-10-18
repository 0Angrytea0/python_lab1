import copy
import inspect
import json
import subprocess
import sys
import unittest
from dataclasses import asdict, replace
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from school_lab.analyzers import LengthAnalyzer, MissingExplanationAnalyzer, TemplateAnalyzer, nonempty_line_numbers, template_ranges
from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.errors import AnalysisFailure, SubmissionError
from school_lab.hashing import stable_hash, submission_hash
from school_lab.importing import import_source
from school_lab.models import AnalysisContext, Assignment, Evidence, Finding
from school_lab.parsing import parse_submission
from school_lab.plugins import load_plugins
from school_lab.registry import AnalyzerRegistry
from school_lab.reports import validate_report
from school_lab.sources import InMemorySource, JSONLSource, StringIOSource
from school_lab.timing import timed
from school_declaration.plugin import DeclarationAnalyzer
from test_stage_a import DATA, example

ROOT = DATA.parent


def context():
    return AnalysisContext(load_assignments(DATA / "assignments.json")["assignment-01"])


class AnalyzerContractTests(unittest.TestCase):
    def test_sources_and_analyzers_share_contract(self):
        values = [json.loads(s) for s in (DATA / "submissions.jsonl").read_text(encoding="utf-8").splitlines()]
        stream = StringIO((DATA / "submissions.jsonl").read_text(encoding="utf-8"))
        self.addCleanup(stream.close)
        for source in (InMemorySource(values), JSONLSource(DATA / "submissions.jsonl"), StringIOSource(stream)):
            app = build_application(); load_plugins(app.registry)
            summary = import_source(source, app.submissions)
            for submission_id in summary.accepted:
                original = app.repository.get(submission_id)
                before = asdict(original)
                for name in ("length", "template", "declaration", "missing-explanation"):
                    with self.subTest(source=type(source).__name__, id=submission_id, analyzer=name):
                        first = app.analysis.run(submission_id, name, context())
                        second = app.analysis.run(submission_id, name, context())
                        validate_report(first, original, context())
                        self.assertEqual(first.findings, second.findings)
                        self.assertEqual(first.submission_hash, submission_hash(original))
                        self.assertEqual(first.config_hash, second.config_hash)
                        self.assertNotEqual(first.report_id, second.report_id)
                        self.assertEqual(first.analyzer_id, name)
                        self.assertTrue(first.analyzer_version)
                        self.assertEqual(asdict(original), before)

    def test_third_analyzer_without_service_changes(self):
        app = build_application(); raw = example()
        raw["ai_declaration"] = {"used": True, "tool": "учебный помощник",
                                 "purpose": "обсуждение решения", "verified_by_student": False}
        app.submissions.accept(raw); original_service = app.analysis
        app.registry.register("declaration", DeclarationAnalyzer)
        report = app.analysis.run(raw["submission_id"], "declaration", context())
        self.assertIs(app.analysis, original_service)
        self.assertTrue(report.review_required)
        self.assertIn("Декларация заполнена", report.findings[0].explanation)

    def test_declaration_missing_rejected_at_input(self):
        raw = example(); raw["ai_declaration"].update(used=True, tool=None, purpose=None)
        with self.assertRaises(SubmissionError): parse_submission(raw)

        good = parse_submission(example())
        malformed = replace(good, ai_declaration=replace(good.ai_declaration, used=True))
        self.assertTrue(DeclarationAnalyzer().analyze(malformed, context()).review_required)

    def test_missing_explanation_reports_only_code_without_text(self):
        for text, code, missing in [("", "\nprint(1)\n", True), (" \n", "print(1)", True),
                                    ("Пояснение", "print(1)", False), ("Только текст", "", False)]:
            raw = example(); raw.update(text=text, code=code)
            before = copy.deepcopy(raw)
            app = build_application(); service = app.analysis
            app.submissions.accept(raw)
            with self.subTest(text=text, code=code):
                report = service.run(raw["submission_id"], "missing-explanation", context())
                self.assertIs(app.analysis, service)
                self.assertEqual(report.review_required, missing)
                self.assertEqual(report.findings[0].kind, "rubric_feedback")
                self.assertIsNone(report.findings[0].score)
                self.assertEqual(tuple(e.start_line for e in report.findings[0].evidence),
                                 nonempty_line_numbers(code) if missing else ())
                if missing: self.assertIn("пояснение в text отсутствует", report.findings[0].explanation)
                self.assertEqual(raw, before)

    def test_length_evidence_uses_original_lines(self):
        raw = example(); raw.update(text="\n a \n\n b\n", code="\nprint(1)\n")
        value = parse_submission(raw); report = LengthAnalyzer().analyze(value, context())
        self.assertEqual(nonempty_line_numbers(raw["text"]), (2, 4))
        self.assertIn("text=2, code=1", report.findings[0].explanation)
        self.assertEqual([(e.field, e.start_line, e.end_line) for e in report.findings[0].evidence],
                         [("text", 2, 2), ("text", 4, 4), ("code", 2, 2)])
        self.assertIsNone(report.findings[0].score)
        self.assertEqual(value.text, raw["text"])

    def test_exact_multiline_template_cases(self):
        cases = [("a\nb\n", "a\nb\n", ((1, 2),)),
                 ("a\n b\n", "a\nb\n", ()),
                 ("a\nb\na\nb\n", "a\nb\n", ((1, 2), (3, 4))),
                 ("\na\nb\n", "a\nb\n", ((2, 3),)),
                 ("x\ny\n", "a\nb\n", ()), ("a\n", " \n", ()),
                 ("a\n", "", ()), ("a\na\na\n", "a\na\n", ((1, 2), (2, 3)))]
        for code, template, expected in cases:
            with self.subTest(code=code, template=template):
                self.assertEqual(template_ranges(code, template), expected)
                raw = example(); raw["code"] = code
                ctx = replace(context(), assignment=replace(context().assignment, allowed_template=template))
                report = TemplateAnalyzer().analyze(parse_submission(raw), ctx)
                self.assertEqual(tuple((e.start_line, e.end_line) for e in report.findings[0].evidence), expected)
                self.assertEqual(report.findings[0].kind, "similarity")
                self.assertIsNone(report.findings[0].score)
                if expected: self.assertIn("разрешено", report.findings[0].explanation)

    def test_all_direct_analyzers_reject_wrong_context(self):
        ctx = replace(context(), assignment=Assignment("different", "", ()))
        for analyzer in (LengthAnalyzer(), TemplateAnalyzer(), DeclarationAnalyzer(), MissingExplanationAnalyzer()):
            with self.subTest(analyzer=type(analyzer).__name__), self.assertRaises(AnalysisFailure):
                analyzer.analyze(parse_submission(example()), ctx)


class ReportBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.value = parse_submission(example()); self.ctx = context()
        self.good = LengthAnalyzer().analyze(self.value, self.ctx)

    def test_invalid_scores(self):
        for score in (True, float("nan"), float("inf"), -0.1, 1.5, "0.5", 10 ** 1000):
            report = replace(self.good, findings=(replace(self.good.findings[0], score=score),))
            with self.subTest(score=repr(score)[:30]), self.assertRaises(AnalysisFailure):
                validate_report(report, self.value, self.ctx)
        for score in (0, 0.5, 1, None):
            validate_report(replace(self.good, findings=(replace(self.good.findings[0], score=score),)), self.value, self.ctx)

    def test_invalid_evidence(self):
        sid = self.value.submission_id
        cases = [Evidence(sid, "code", 0, 1), Evidence(sid, "code", 1, 1000),
                 Evidence(sid, "code", 2, 1), Evidence(sid, "missing", 1, 1),
                 Evidence("other", "text", 1, 1), Evidence(sid, "code", True, 1),
                 Evidence(sid, "code", 1, 1.0)]
        for evidence in cases:
            report = replace(self.good, findings=(replace(self.good.findings[0], evidence=(evidence,)),))
            with self.subTest(evidence=evidence), self.assertRaises(AnalysisFailure):
                validate_report(report, self.value, self.ctx)

    def test_metadata_and_structure(self):
        variants = [None, {}, replace(self.good, submission_id="other"),
                    replace(self.good, submission_hash="bad"), replace(self.good, config_hash="bad"),
                    replace(self.good, analyzer_id=""), replace(self.good, analyzer_version=1),
                    replace(self.good, report_id=" "), replace(self.good, review_required=1),
                    replace(self.good, created_at="2026-09-01T10:00:00"),
                    replace(self.good, created_at="bad"), replace(self.good, findings=[]),
                    replace(self.good, findings=()), replace(self.good, findings=({},)),
                    replace(self.good, findings=(Finding("wrong", None, (), "test"),)),
                    replace(self.good, findings=(Finding("similarity", None, (), " "),)),
                    replace(self.good, findings=(Finding("similarity", None, [], "test"),))]
        for report in variants:
            with self.subTest(report=repr(report)[:100]), self.assertRaises(AnalysisFailure):
                validate_report(report, self.value, self.ctx)

    def test_config_changes_invalidate_previous_report(self):
        variants = [replace(self.ctx, config_version="2"),
                    replace(self.ctx, assignment=replace(self.ctx.assignment, allowed_template="other"))]
        for ctx in variants:
            report = LengthAnalyzer().analyze(self.value, ctx)
            self.assertEqual(report.config_hash, stable_hash(ctx.config_payload()))
            self.assertNotEqual(report.config_hash, self.good.config_hash)
            validate_report(report, self.value, ctx)
            with self.assertRaises(AnalysisFailure): validate_report(self.good, self.value, ctx)


class RegistryAndServiceTests(unittest.TestCase):
    def test_unknown_duplicate_and_invalid_factories(self):
        registry = AnalyzerRegistry()
        with self.assertRaises(AnalysisFailure): registry.create("unknown")
        registry.register("length", LengthAnalyzer)
        for name, factory in [("length", LengthAnalyzer), (" ", LengthAnalyzer), ("bad", None)]:
            with self.subTest(name=name), self.assertRaises(AnalysisFailure): registry.register(name, factory)
        registry.register("wrong", LengthAnalyzer)
        with self.assertRaises(AnalysisFailure): registry.create("wrong")
        registry.register("object", object)
        with self.assertRaises(AnalysisFailure): registry.create("object")

    def test_error_and_bad_report_do_not_change_submission(self):
        app = build_application(); app.submissions.accept(example())
        original = app.repository.get("sub-001"); before = asdict(original)
        for behavior in ("raise", "bad_hash", "bad_analyzer", "bad_version", "wrong_type"):
            class Broken:
                analyzer_id = "broken"
                analyzer_version = "1.0"
                def analyze(self, submission, ctx):
                    if behavior == "raise": raise RuntimeError("plugin error")
                    if behavior == "wrong_type": return {}
                    good = LengthAnalyzer().analyze(submission, ctx)
                    if behavior == "bad_hash": return replace(good, analyzer_id="broken", submission_hash="bad")
                    if behavior == "bad_version": return replace(good, analyzer_id="broken", analyzer_version="999")
                    return good
            registry = AnalyzerRegistry(); registry.register("broken", Broken)
            from school_lab.services import AnalysisService
            with self.subTest(behavior=behavior), self.assertRaises(AnalysisFailure) as caught:
                AnalysisService(app.repository, registry).run("sub-001", "broken", context())
            if behavior == "raise": self.assertIsInstance(caught.exception.__cause__, RuntimeError)
            self.assertEqual(asdict(original), before)
            self.assertIs(app.repository.get("sub-001"), original)

    def test_missing_submission_and_wrong_assignment(self):
        app = build_application()
        with self.assertRaises(AnalysisFailure): app.analysis.run("missing", "length", context())
        app.submissions.accept(example())
        ctx = replace(context(), assignment=Assignment("different", "", ()))
        with self.assertRaises(AnalysisFailure): app.analysis.run("sub-001", "length", ctx)
        self.assertEqual(len(build_application().repository), 0)

    def test_installed_entry_point_and_duplicate(self):
        registry = AnalyzerRegistry()
        self.assertIn("declaration", load_plugins(registry))
        self.assertIsInstance(registry.create("declaration"), DeclarationAnalyzer)
        with self.assertRaises(AnalysisFailure): load_plugins(registry)

    def test_entry_point_import_error(self):
        class BrokenEntry:
            name = "unimportable"
            def load(self): raise ImportError("test dependency missing")
        with patch("school_lab.plugins.entry_points", return_value=[BrokenEntry()]):
            with self.assertRaises(AnalysisFailure) as caught: load_plugins(AnalyzerRegistry())
        self.assertIsInstance(caught.exception.__cause__, ImportError)


class AssignmentTests(unittest.TestCase):
    def test_valid_assignment_from_lecture(self):
        assignment = load_assignments(DATA / "assignments.json")["assignment-01"]
        self.assertEqual(assignment.allowed_template, "from typing import Iterable\n")
        self.assertEqual(assignment.requirements, ("Наличие функции solve",))

    def test_invalid_assignments(self):
        base = asdict(context().assignment); base["requirements"] = list(base["requirements"])
        cases = [{}, [base, base], [{**base, "extra": 1}], [{**base, "requirements": "text"}],
                 [{**base, "requirements": [1]}], [{**base, "assignment_id": " "}],
                 [{"assignment_id": "x"}]]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "assignments.json"
            for value in cases:
                path.write_text(json.dumps(value), encoding="utf-8")
                with self.subTest(value=value), self.assertRaises(SubmissionError): load_assignments(path)


class TimingTests(unittest.TestCase):
    def test_signature_metadata_return_and_exception(self):
        measurements = []
        def count(text: str, *, fail: bool = False) -> int:

            if fail: raise ValueError("expected")
            return len(nonempty_line_numbers(text))
        count.__doc__ = "metadata fixture"
        count = timed(measurements.append)(count)
        self.assertEqual(count("a\n\nb\n"), 2)
        self.assertEqual(count.__name__, "count")
        self.assertEqual(count.__doc__, "metadata fixture")
        self.assertEqual(inspect.signature(count), inspect.signature(count.__wrapped__))
        self.assertEqual(count.__annotations__, count.__wrapped__.__annotations__)
        with self.assertRaises(ValueError): count("", fail=True)
        self.assertEqual(len(measurements), 2)
        self.assertTrue(all(m.duration_ms >= 0 for m in measurements))


class CLITests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "school_lab", *map(str, args)],
                              capture_output=True, text=True, encoding="utf-8", cwd=ROOT)

    def test_success_duplicate_conflict_and_invalid(self):
        cases = [("submissions.jsonl", 0, 12, 0), ("mixed.jsonl", 1, 2, 3),
                 ("invalid_submissions.jsonl", 1, 0, 8)]
        for file, status, accepted, errors in cases:
            result = self.run_cli("import", DATA / file)
            with self.subTest(file=file):
                self.assertEqual(result.returncode, status, result.stderr)
                output = json.loads(result.stdout)
                self.assertEqual(len(output["accepted"]), accepted)
                self.assertEqual(len(output["errors"]), errors)
        result = self.run_cli("import", DATA / "submissions.jsonl", DATA / "submissions.jsonl")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(json.loads(result.stdout)["duplicate"]), 12)

    def test_analysis_with_external_third_analyzer(self):
        result = self.run_cli("analyze", DATA / "submissions.jsonl", "--assignments", DATA / "assignments.json", "--with-declaration")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(len(output["reports"]), 36)
        self.assertFalse(output["analysis_errors"])

    def test_missing_explanation_can_be_selected_in_cli(self):
        result = self.run_cli("analyze", DATA / "submissions.jsonl", "--assignments",
                              DATA / "assignments.json", "--analyzer", "missing-explanation")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual(len(output["reports"]), 12)
        self.assertTrue(all(r["analyzer_id"] == "missing-explanation" for r in output["reports"]))
        self.assertFalse(output["analysis_errors"])

    def test_bad_numeric_and_unicode_records_return_json_and_continue(self):
        first = example(); second = copy.deepcopy(first); second["submission_id"] = "after-errors"
        bad_unicode = copy.deepcopy(first); bad_unicode["code"] = "\ud800"
        content = "\n".join([json.dumps(first), '{"value":' + "9" * 5000 + '}',
                              json.dumps(bad_unicode), json.dumps(second)]) + "\n"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "input.jsonl"; path.write_text(content, encoding="utf-8")
            result = self.run_cli("import", path)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")
        output = json.loads(result.stdout)
        self.assertEqual(output["accepted"], [first["submission_id"], "after-errors"])
        self.assertEqual([e["line_no"] for e in output["errors"]], [2, 3])
        self.assertEqual([e["code"] for e in output["errors"]], ["invalid_json", "schema_error"])

    def test_unknown_analyzer_returns_user_error(self):
        result = self.run_cli("analyze", DATA / "submissions.jsonl", "--assignments", DATA / "assignments.json", "--analyzer", "unknown")
        self.assertEqual(result.returncode, 1)
        output = json.loads(result.stdout)
        self.assertEqual(len(output["analysis_errors"]), 12)
        self.assertEqual(output["reports"], [])
        self.assertNotIn("Traceback", result.stderr)

    def test_missing_file_and_invalid_assignment_file(self):
        result = self.run_cli("import", DATA / "does-not-exist.jsonl")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["code"], "io_error")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "bad.json"; path.write_text("{}", encoding="utf-8")
            result = self.run_cli("analyze", DATA / "submissions.jsonl", "--assignments", path)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(json.loads(result.stdout)["code"], "schema_error")
