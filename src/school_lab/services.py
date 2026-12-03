from dataclasses import dataclass
from typing import Literal
from school_lab.contracts import Analyzer
from school_lab.errors import AnalysisFailure, SubmissionError
from school_lab.models import AnalysisContext, AnalysisReport
from school_lab.registry import AnalyzerRegistry
from school_lab.reports import validate_report
from school_lab.hashing import submission_hash
from school_lab.models import Submission
from school_lab.parsing import parse_submission
from school_lab.repositories import SubmissionRepository


@dataclass(frozen=True, slots=True)
class Acceptance:
    status: Literal["accepted", "duplicate"]
    submission: Submission
    content_hash: str

    @property
    def submission_id(self) -> str:
        return self.submission.submission_id


class SubmissionService:
    def __init__(self, repository: SubmissionRepository) -> None:
        self.repository = repository

    def accept(self, raw: object) -> Acceptance:
        value = parse_submission(raw)
        digest = submission_hash(value)
        previous = self.repository.get(value.submission_id)
        if previous is not None:
            if submission_hash(previous) != digest:
                raise SubmissionError("conflict", "submission_id", "Для новой версии нужен новый submission_id")
            return Acceptance("duplicate", previous, digest)
        self.repository.add(value)
        return Acceptance("accepted", value, digest)


def analyze_checked(analyzer: Analyzer, value: Submission, context: AnalysisContext) -> AnalysisReport:
    try:
        report = analyzer.analyze(value, context)
        validate_report(report, value, context)
        if report.analyzer_id != analyzer.analyzer_id or report.analyzer_version != analyzer.analyzer_version:
            raise AnalysisFailure("Отчёт не соответствует вызванному анализатору")
    except AnalysisFailure:
        raise
    except Exception as exc:
        raise AnalysisFailure(f"Ошибка анализатора {analyzer.analyzer_id}: {type(exc).__name__}") from exc
    return report


class AnalysisService:
    def __init__(self, repository: SubmissionRepository, registry: AnalyzerRegistry) -> None:
        self.repository = repository
        self.registry = registry

    def run(self, submission_id: str, analyzer_name: str, context: AnalysisContext) -> AnalysisReport:
        value = self.repository.get(submission_id)
        if value is None:
            raise AnalysisFailure("Сдача ещё не принята")
        if value.assignment_id != context.assignment.assignment_id:
            raise AnalysisFailure("Контекст относится к другому заданию")
        analyzer = self.registry.create(analyzer_name)

        return analyze_checked(analyzer, value, context)
