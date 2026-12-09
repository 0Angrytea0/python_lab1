import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, closing
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

from school_lab.attempts import AttemptJournal, INTERRUPTED
from school_lab.errors import SubmissionError
from school_lab.job_history import AnalysisJob, check_key, check_update
from school_lab.models import AnalysisReport, Evidence, Finding, Submission
from school_lab.parsing import parse_submission

SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    submission_id TEXT PRIMARY KEY, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    job_id TEXT PRIMARY KEY, request_key TEXT UNIQUE,
    submission_id TEXT NOT NULL REFERENCES submissions, submission_hash TEXT NOT NULL,
    analyzer_id TEXT NOT NULL, config_hash TEXT NOT NULL, attempt_no INTEGER NOT NULL,
    created_at TEXT NOT NULL, status TEXT NOT NULL,
    started_at TEXT, finished_at TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS job_attempts ON jobs(submission_hash, analyzer_id, config_hash);
CREATE TABLE IF NOT EXISTS reports (
    job_id TEXT PRIMARY KEY REFERENCES jobs, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS attempts (
    job_id TEXT NOT NULL REFERENCES jobs, attempt_no INTEGER NOT NULL,
    started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL,
    error_code TEXT, analyzer_version TEXT,
    PRIMARY KEY (job_id, attempt_no)
);
"""


def encode(value: object) -> str:
    return json.dumps(asdict(value), ensure_ascii=False, allow_nan=False)


def decode_job(row: sqlite3.Row) -> AnalysisJob:
    fields = dict(row)
    del fields["request_key"]
    for field in ("created_at", "started_at", "finished_at"):
        if fields[field] is not None:
            fields[field] = datetime.fromisoformat(fields[field])
    return AnalysisJob(**fields)


class SQLiteHistory:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.attempts = AttemptJournal(self.db)
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.executescript(SCHEMA)
        except BaseException:
            self.db.close()
            raise

    def __enter__(self) -> "SQLiteHistory":
        return self

    def __exit__(self, *exc: object) -> None:
        self.db.close()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    @contextmanager
    def runner_lock(self) -> Iterator[bool]:
        with closing(sqlite3.connect(str(self.path) + ".runner", timeout=0)) as lock:
            try:
                lock.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
                yield False
            else:
                try:
                    yield True
                finally:
                    lock.rollback()

    def recover(self) -> int:
        with self.transaction():
            end = datetime.now(timezone.utc).isoformat()
            self.db.execute("UPDATE attempts SET status='interrupted',error_code='worker_exit',finished_at=? "
                            "WHERE status='running' AND job_id IN (SELECT job_id FROM jobs WHERE status='running')", (end,))
            cursor = self.db.execute(
                "UPDATE jobs SET status='failed',finished_at=?,error=? WHERE status IN ('pending','running')",
                (end, INTERRUPTED))
        return cursor.rowcount

    def get(self, submission_id: str) -> Submission | None:
        row = self.db.execute("SELECT payload FROM submissions WHERE submission_id=?", (submission_id,)).fetchone()
        return parse_submission(json.loads(row[0])) if row else None

    def add(self, value: Submission) -> None:
        try:
            self.db.execute("INSERT INTO submissions VALUES (?,?)", (value.submission_id, encode(value)))
        except sqlite3.IntegrityError as exc:
            raise SubmissionError("conflict", "submission_id", "Сдача уже сохранена") from exc

    def lookup(self, key: str) -> AnalysisJob | None:
        row = self.db.execute("SELECT * FROM jobs WHERE request_key=?", (key,)).fetchone()
        return decode_job(row) if row else None

    def reserve(self, draft: AnalysisJob, submission: Submission, key: str | None) -> tuple[AnalysisJob, bool]:
        with self.transaction():
            if key is not None:
                previous = self.lookup(key)
                if previous:
                    check_key(previous, draft)
                    return previous, False
                attempt = self.db.execute(
                    "SELECT COALESCE(MAX(attempt_no),0)+1 FROM jobs WHERE submission_hash=? AND analyzer_id=? AND config_hash=?",
                    draft.signature).fetchone()[0]
                draft = replace(draft, attempt_no=attempt)
            original = self.get(submission.submission_id)
            if original is None:
                self.add(submission)
            elif original != submission:
                raise SubmissionError("conflict", "submission_id", "Содержимое сохранённой сдачи изменено")
            self.db.execute(
                "INSERT INTO jobs(job_id,request_key,submission_id,submission_hash,analyzer_id,config_hash,"
                "attempt_no,created_at,status) VALUES (?,?,?,?,?,?,?,?,?)",
                (draft.job_id, key, draft.submission_id, *draft.signature, draft.attempt_no,
                 draft.created_at.isoformat(), draft.status))
        return draft, True

    def job(self, job_id: str) -> AnalysisJob:
        row = self.db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        return decode_job(row)

    def update(self, job: AnalysisJob, report: AnalysisReport | None = None) -> None:
        with self.transaction():
            previous = self.job(job.job_id)
            if previous == job and report is not None and self.report(job.job_id) == report:
                return
            check_update(previous, job, report)
            if job.finished_at is not None:
                codes = {"failed": "permanent", "timed_out": "timeout", "cancelled": "cancelled"}
                self.attempts.finish(job.job_id, job.status, codes.get(job.status), job.finished_at)
            self.db.execute("UPDATE jobs SET status=?,started_at=?,finished_at=?,error=? WHERE job_id=?",
                            (job.status, job.started_at.isoformat() if job.started_at else None,
                             job.finished_at.isoformat() if job.finished_at else None, job.error, job.job_id))
            if report is not None:
                self.db.execute("INSERT INTO reports VALUES (?,?)", (job.job_id, encode(report)))

    def report(self, job_id: str) -> AnalysisReport | None:
        row = self.db.execute("SELECT payload FROM reports WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            return None
        fields = json.loads(row[0])
        findings = []
        for item in fields["findings"]:
            item["evidence"] = tuple(Evidence(**part) for part in item["evidence"])
            findings.append(Finding(**item))
        return AnalysisReport(**{**fields, "findings": tuple(findings)})
