import math
from datetime import datetime, timezone
from uuid import uuid4
from school_lab.errors import AnalysisFailure, SubmissionError
from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import AnalysisContext, AnalysisReport, Evidence, Finding, Submission
from school_lab.parsing import validate_timestamp


def validate_report(report: AnalysisReport, value: Submission, ctx: AnalysisContext) -> None:
    if value.assignment_id != ctx.assignment.assignment_id:
        raise AnalysisFailure("Контекст относится к другому заданию")
    if not isinstance(report, AnalysisReport):
        raise AnalysisFailure("Ожидается AnalysisReport")
    if report.submission_id != value.submission_id or report.submission_hash != submission_hash(value):
        raise AnalysisFailure("Отчёт относится к другой версии сдачи")
    if report.config_hash != stable_hash(ctx.config_payload()):
        raise AnalysisFailure("Отчёт относится к другой конфигурации")
    for label in (report.report_id, report.analyzer_id, report.analyzer_version):
        if not isinstance(label, str) or not label.strip():
            raise AnalysisFailure("Идентификаторы и версия должны быть непустыми строками")
    if type(report.review_required) is not bool:
        raise AnalysisFailure("review_required должен быть bool")
    try:
        validate_timestamp(report.created_at, "created_at")
    except SubmissionError as exc:
        raise AnalysisFailure(str(exc)) from exc
    if not isinstance(report.findings, tuple) or not report.findings:
        raise AnalysisFailure("findings должен быть непустым кортежем")
    for finding in report.findings:
        if not isinstance(finding, Finding):
            raise AnalysisFailure("Ожидается Finding")
        if finding.kind not in ("similarity", "rubric_feedback", "processing_error"):
            raise AnalysisFailure("Неизвестный вид наблюдения")
        score = finding.score
        if score is not None:
            if type(score) not in (int, float):
                raise AnalysisFailure("score должен быть числом, bool не допускается")
            try:
                valid_score = math.isfinite(score) and 0 <= score <= 1
            except OverflowError:
                valid_score = False
            if not valid_score:
                raise AnalysisFailure("score должен быть конечным числом от 0 до 1")
        if not isinstance(finding.explanation, str) or not finding.explanation.strip():
            raise AnalysisFailure("Требуется объяснение")
        if not isinstance(finding.evidence, tuple):
            raise AnalysisFailure("evidence должен быть кортежем")
        for evidence in finding.evidence:
            if not isinstance(evidence, Evidence):
                raise AnalysisFailure("Ожидается Evidence")
            if evidence.submission_id != value.submission_id or evidence.field not in ("text", "code"):
                raise AnalysisFailure("Неизвестный объект или поле evidence")
            if type(evidence.start_line) is not int or type(evidence.end_line) is not int:
                raise AnalysisFailure("Номера строк должны быть int")
            count = len(getattr(value, evidence.field).splitlines())
            if not 1 <= evidence.start_line <= evidence.end_line <= count:
                raise AnalysisFailure("Evidence выходит за границы исходного содержимого")


def make_report(value: Submission, ctx: AnalysisContext, analyzer_id: str, version: str,
                findings: tuple[Finding, ...], *, review_required: bool = False) -> AnalysisReport:
    report = AnalysisReport(
        str(uuid4()), value.submission_id, submission_hash(value), analyzer_id, version,
        stable_hash(ctx.config_payload()), findings, datetime.now(timezone.utc).isoformat(), review_required,
    )
    validate_report(report, value, ctx)
    return report
