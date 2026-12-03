import asyncio
import math
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import AnalysisContext, AnalysisReport, Submission

type JobStatus = Literal["pending", "running", "succeeded", "failed", "cancelled", "timed_out"]
type RunAnalysis = Callable[[Submission, str, AnalysisContext], Awaitable[AnalysisReport]]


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


class QueueFull(Exception):
    pass


class JobExecutor:
    def __init__(self, analyze: RunAnalysis, concurrency_limit: int, queue_limit: int, timeout: float) -> None:
        if type(concurrency_limit) is not int or type(queue_limit) is not int or concurrency_limit < 1 or queue_limit < 0:
            raise ValueError("Лимит исполнителей должен быть положительным, размер очереди — неотрицательным")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Время выполнения должно быть положительным и конечным")
        self.analyze = analyze
        self.limit = concurrency_limit
        self.queue_limit = queue_limit
        self.timeout = timeout
        self._jobs: dict[str, AnalysisJob] = {}
        self._reports: dict[str, AnalysisReport] = {}
        self._waiting: OrderedDict[str, tuple[Submission, AnalysisContext]] = OrderedDict()
        self._active: dict[str, asyncio.Task] = {}
        self._idle = asyncio.Event()
        self._idle.set()
        self._open = False

    async def __aenter__(self) -> "JobExecutor":
        if self._open:
            raise RuntimeError("Исполнитель уже запущен")
        self._open = True
        return self

    async def __aexit__(self, *exc: object) -> None:
        self._open = False
        for key in [*self._waiting, *self._active]:
            self.cancel(key)
        await self.wait()

    def submit(self, submission: Submission, analyzer_id: str, context: AnalysisContext) -> AnalysisJob:
        if not self._open:
            raise RuntimeError("Исполнитель закрыт")
        if len(self._active) >= self.limit and len(self._waiting) >= self.queue_limit:
            raise QueueFull("Очередь анализа заполнена")
        job = AnalysisJob(str(uuid4()), submission.submission_id, submission_hash(submission),
                          analyzer_id, stable_hash(context.config_payload()), 1, datetime.now(timezone.utc))
        self._jobs[job.job_id] = job
        self._waiting[job.job_id] = (submission, context)
        self._idle.clear()
        self._dispatch()
        return job

    def _dispatch(self) -> None:
        while self._open and self._waiting and len(self._active) < self.limit:
            key, (submission, context) = self._waiting.popitem(last=False)
            self._active[key] = asyncio.create_task(self._run(key, submission, context))

    def _finish(self, key: str, status: JobStatus, error: str | None = None) -> None:
        self._jobs[key] = replace(self._jobs[key], status=status, error=error, finished_at=datetime.now(timezone.utc))

    async def _run(self, key: str, submission: Submission, context: AnalysisContext) -> None:
        try:
            job = self._jobs[key]
            if job.status == "cancelled":
                return
            self._jobs[key] = replace(job, status="running", started_at=datetime.now(timezone.utc))
            deadline = asyncio.timeout(self.timeout)
            try:
                async with deadline:
                    report = await self.analyze(submission, job.analyzer_id, context)
            except TimeoutError:
                if not deadline.expired():
                    raise
                self._finish(key, "timed_out", "Истекло время выполнения")
            else:
                self._reports[key] = report
                self._finish(key, "succeeded")
        except asyncio.CancelledError:
            self._finish(key, "cancelled")
            raise
        except Exception as exc:
            self._finish(key, "failed", f"{type(exc).__name__}: {exc}")
        finally:
            del self._active[key]
            self._dispatch()
            if not self._active and not self._waiting:
                self._idle.set()

    def cancel(self, key: str) -> bool:
        job = self._jobs[key]
        if job.status == "pending":
            self._waiting.pop(key, None)
            self._finish(key, "cancelled")
            return True
        if job.status == "running" and not self._active[key].cancelling():
            return self._active[key].cancel()
        return False

    def get(self, key: str) -> AnalysisJob:
        return self._jobs[key]

    def report(self, key: str) -> AnalysisReport | None:
        return self._reports.get(key)

    async def wait(self) -> None:
        await self._idle.wait()
