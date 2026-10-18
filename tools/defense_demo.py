import copy
import hashlib
import inspect
import json
from dataclasses import asdict, replace
from importlib.metadata import entry_points
from io import StringIO
from pathlib import Path
from school_lab.analyzers import LengthAnalyzer
from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.errors import AnalysisFailure, SubmissionError
from school_lab.hashing import stable_hash, submission_hash
from school_lab.importing import import_source
from school_lab.models import AnalysisContext, AnalysisReport, Evidence, Submission
from school_lab.parsing import parse_submission
from school_lab.plugins import load_plugins
from school_lab.reports import validate_report
from school_lab.services import AnalysisService
from school_lab.sources import InMemorySource, JSONLSource, StringIOSource
from school_lab.timing import timed

ROOT = Path(__file__).resolve().parents[1]


class FailingAnalyzer:
    analyzer_id = "failing"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        raise RuntimeError("Проверочная ошибка анализатора")


def main() -> None:
    data = ROOT / "data"
    values = [json.loads(line) for line in (data / "submissions.jsonl").read_text(encoding="utf-8").splitlines()]
    invalid = [json.loads(line) for line in (data / "invalid_submissions.jsonl").read_text(encoding="utf-8").splitlines()]
    context = AnalysisContext(load_assignments(data / "assignments.json")["assignment-01"])
    errors = []
    for raw in invalid:
        snapshot = copy.deepcopy(raw)
        try:
            parse_submission(raw)
        except SubmissionError as exc:
            errors.append({**exc.to_dict(), "input_unchanged": raw == snapshot})
        else:
            raise AssertionError("Некорректная запись прошла проверку")
    app = build_application()
    original = copy.deepcopy(values[0])
    first = app.submissions.accept(original)
    duplicate = app.submissions.accept(copy.deepcopy(original))
    digest = submission_hash(first.submission)
    conflict_raw = copy.deepcopy(original)
    conflict_raw["text"] = "Другое содержимое с тем же ID"
    try:
        app.submissions.accept(conflict_raw)
    except SubmissionError as exc:
        conflict_error = exc.to_dict()
    else:
        raise AssertionError("Конфликт не найден")
    acceptance = {"first_status": first.status, "second_status": duplicate.status,
                  "same_saved_object": duplicate.submission is first.submission,
                  "repository_size": len(app.repository), "conflict": conflict_error,
                  "original_preserved": submission_hash(app.repository.get(first.submission_id)) == digest,
                  "input_unchanged": original == values[0]}
    length = app.analysis.run(first.submission_id, "length", context)
    template = app.analysis.run(first.submission_id, "template", context)
    raw_before_analysis = asdict(first.submission)
    validate_report(length, first.submission, context)
    analysis_unchanged = asdict(app.repository.get(first.submission_id)) == raw_before_analysis
    resources = {}
    for mode in ("normal", "early_exit", "exception"):
        source = JSONLSource(data / "submissions.jsonl")
        read_count = 0
        error = None
        try:
            with source.open() as records:
                for record in records:
                    read_count += 1
                    if mode == "early_exit":
                        break
                    if mode == "exception":
                        raise RuntimeError("Ошибка потребителя")
        except RuntimeError as exc:
            error = str(exc)
        resources[mode] = {"records_read": read_count, "file_closed": source.last_closed, "error": error}
    sources = {}
    stream = StringIO((data / "submissions.jsonl").read_text(encoding="utf-8"))
    stream.seek(5)
    for source in (InMemorySource(values), JSONLSource(data / "submissions.jsonl"), StringIOSource(stream)):
        with source.open() as records:
            loaded = list(records)
        summary = import_source(source, build_application().submissions)
        sources[type(source).__name__] = {"records": len(loaded), "raw_matches": [r.raw for r in loaded] == values,
                                          "line_numbers_match": [r.line_no for r in loaded] == list(range(1, len(values) + 1)),
                                          "accepted": len(summary.accepted), "errors": len(summary.errors)}
    stringio_resource = {"closed_by_source": stream.closed, "position_restored": stream.tell() == 5}
    stream.close()
    stringio_resource["closed_by_owner"] = stream.closed
    exercise_app = build_application()
    exercise_raw = copy.deepcopy(values[0]); exercise_raw.update(text="", code="\nprint(1)\n")
    exercise_app.submissions.accept(exercise_raw)
    missing_report = exercise_app.analysis.run(exercise_raw["submission_id"], "missing-explanation", context)
    app.registry.register("failing", FailingAnalyzer)
    try:
        app.analysis.run(first.submission_id, "failing", context)
    except AnalysisFailure as exc:
        failing = {"exception": type(exc).__name__, "message": str(exc), "cause": type(exc.__cause__).__name__,
                   "original_preserved": asdict(app.repository.get(first.submission_id)) == raw_before_analysis}
    else:
        raise AssertionError("Ошибка анализатора скрыта")
    bad_evidence = Evidence(first.submission_id, "code", 0, 1)
    invalid_report = replace(length, findings=(replace(length.findings[0], evidence=(bad_evidence,)),))
    try:
        validate_report(invalid_report, first.submission, context)
    except AnalysisFailure as exc:
        evidence_error = {"start_line": 0, "end_line": 1, "exception": type(exc).__name__, "message": str(exc)}
    else:
        raise AssertionError("Неверные границы evidence приняты")
    new_context = replace(context, config_version="2")
    try:
        validate_report(length, first.submission, new_context)
    except AnalysisFailure as exc:
        config_error = str(exc)
    else:
        raise AssertionError("Старая конфигурация принята")
    extension_app = build_application()
    extension_app.submissions.accept(values[2])
    service = extension_app.analysis
    service_path = Path(inspect.getfile(AnalysisService))
    service_sha = hashlib.sha256(service_path.read_bytes()).hexdigest()
    try:
        service.run("sub-003", "declaration", context)
    except AnalysisFailure as exc:
        before_plugin = str(exc)
    else:
        raise AssertionError("Расширение было подключено до регистрации")
    loaded_names = load_plugins(extension_app.registry)
    third = service.run("sub-003", "declaration", context)
    installed = [{"name": entry.name, "object": entry.value, "distribution": entry.dist.name}
                 for entry in entry_points(group="school_lab.analyzers")]
    extension = {"before_registration": before_plugin, "registered": list(loaded_names), "entry_points": installed,
                 "same_service_instance": extension_app.analysis is service,
                 "service_source_unchanged": hashlib.sha256(service_path.read_bytes()).hexdigest() == service_sha,
                 "service_source_sha256": service_sha, "input_declaration": values[2]["ai_declaration"],
                 "report": asdict(third)}
    measurements = []
    def count(text: str, *, fail: bool = False) -> int:
        if fail:
            raise ValueError("Проверочное исключение")
        return len([line for line in text.splitlines() if line.strip()])
    count.__doc__ = "metadata fixture"
    original_count = count
    count = timed(measurements.append)(count)
    count_result = count(values[0]["code"])
    try:
        count(values[0]["code"], fail=True)
    except ValueError as exc:
        exception_name = type(exc).__name__
    timing = {"result": count_result, "name_preserved": count.__name__ == original_count.__name__,
              "doc_preserved": count.__doc__ == original_count.__doc__,
              "signature_preserved": str(inspect.signature(count)) == str(inspect.signature(original_count)),
              "annotations_preserved": count.__annotations__ == original_count.__annotations__,
              "wrapped_points_to_original": count.__wrapped__ is original_count,
              "exception_preserved": exception_name, "measurement_count": len(measurements)}
    result = {"validation": errors, "acceptance": acceptance, "sources": sources,
              "stringio_resource": stringio_resource, "missing_explanation_report": asdict(missing_report),
              "length_report": asdict(length), "template_report": asdict(template),
              "analysis_input_unchanged": analysis_unchanged, "resources": resources,
              "analyzer_failure": failing, "invalid_evidence": evidence_error,
              "configuration": {"old_config_hash": length.config_hash,
                                "new_config_hash": stable_hash(new_context.config_payload()), "error": config_error},
              "extension": extension, "timing_contract": timing}
    assert all(item["input_unchanged"] for item in errors)
    assert acceptance["same_saved_object"] and acceptance["original_preserved"] and acceptance["input_unchanged"]
    assert all(item["file_closed"] for item in resources.values())
    assert all(item["raw_matches"] and item["line_numbers_match"] and not item["errors"] for item in sources.values())
    assert not stringio_resource["closed_by_source"] and stringio_resource["position_restored"] and stringio_resource["closed_by_owner"]
    assert missing_report.review_required and missing_report.findings[0].score is None
    assert extension["same_service_instance"] and extension["service_source_unchanged"]
    assert timing["measurement_count"] == 2 and all(timing[k] for k in ["name_preserved", "doc_preserved", "signature_preserved", "annotations_preserved", "wrapped_points_to_original"])
    path = ROOT / "results/defense-demo.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
