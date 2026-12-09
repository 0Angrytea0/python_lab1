from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal, Protocol

from school_lab.attempts import AttemptJournal
from school_lab.errors import SubmissionError
from school_lab.hashing import submission_hash
from school_lab.models import AnalysisReport, Submission
from school_lab.repositories import InMemorySubmissionRepository

type JobStatus = Literal["pending", "running", "succeeded", "failed", "cancelled", "timed_out"]


@dataclass(frozen=True, slots=True)
class AnalysisJob:
    job_id: str
    submission_id: str
    submission_hash: str
    analyzer_id: str
    config_hash: str
    attempt_no: int
    created_at: datetime
    status: JobStatus = "pending"
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None

    @property
    def signature(self) -> tuple[str, str, str]:
        return self.submission_hash, self.analyzer_id, self.config_hash


class JobHistory(Protocol):
    attempts: AttemptJournal | None

    def lookup(self, key: str) -> AnalysisJob | None: ...
    def reserve(self, draft: AnalysisJob, submission: Submission, key: str | None) -> tuple[AnalysisJob, bool]: ...
    def update(self, job: AnalysisJob, report: AnalysisReport | None = None) -> None: ...
    def job(self, job_id: str) -> AnalysisJob: ...
    def report(self, job_id: str) -> AnalysisReport | None: ...


def check_key(previous: AnalysisJob, draft: AnalysisJob) -> None:
    if previous.signature != draft.signature:
        raise SubmissionError("conflict", "idempotency_key", "Ключ уже связан с другими параметрами анализа")


def check_update(previous: AnalysisJob, job: AnalysisJob, report: AnalysisReport | None) -> None:
    allowed = {"pending": {"running", "cancelled", "failed"},
               "running": {"succeeded", "failed", "cancelled", "timed_out"}}
    expected = replace(previous, status=job.status, started_at=job.started_at,
                       finished_at=job.finished_at, error=job.error)
    if expected != job or (previous.started_at is not None and job.started_at != previous.started_at):
        raise ValueError("Исходные поля попытки должны быть сохранены")
    if report is not None and report.submission_id != job.submission_id:
        raise ValueError("Отчёт относится к другой сдаче")
    if job.status not in allowed.get(previous.status, set()):
        raise ValueError(f"Недопустимый переход {previous.status} → {job.status}")
    if (job.status == "succeeded") != (report is not None):
        raise ValueError("Для успешного задания требуется отчёт")
    if report and (report.submission_hash, report.analyzer_id, report.config_hash) != job.signature:
        raise ValueError("Отчёт относится к другому запросу")


class MemoryHistory(InMemorySubmissionRepository):
    attempts = None

    def __init__(self) -> None:
        super().__init__()
        self._jobs: dict[str, AnalysisJob] = {}
        self._keys: dict[str, str] = {}
        self._reports: dict[str, AnalysisReport] = {}

    def lookup(self, key: str) -> AnalysisJob | None:
        return self._jobs.get(self._keys.get(key, ""))

    def reserve(self, draft: AnalysisJob, submission: Submission, key: str | None) -> tuple[AnalysisJob, bool]:
        if key is not None:
            previous = self.lookup(key)
            if previous:
                check_key(previous, draft)
                return previous, False
            attempts = (j.attempt_no for j in self._jobs.values() if j.signature == draft.signature)
            draft = replace(draft, attempt_no=1 + max(attempts, default=0))
        original = self.get(submission.submission_id)
        if original is None:
            self.add(submission)
        elif submission_hash(original) != draft.submission_hash:
            raise SubmissionError("conflict", "submission_id", "Содержимое сохранённой сдачи изменено")
        self._jobs[draft.job_id] = draft
        if key is not None:
            self._keys[key] = draft.job_id
        return draft, True

    def job(self, job_id: str) -> AnalysisJob:
        return self._jobs[job_id]

    def report(self, job_id: str) -> AnalysisReport | None:
        return self._reports.get(job_id)

    def update(self, job: AnalysisJob, report: AnalysisReport | None = None) -> None:
        previous = self.job(job.job_id)
        if previous == job and report is not None and self.report(job.job_id) == report:
            return
        check_update(previous, job, report)
        if report is not None:
            self._reports[job.job_id] = report
        self._jobs[job.job_id] = job
