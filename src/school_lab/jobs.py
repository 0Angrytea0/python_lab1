import asyncio
import math
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

from school_lab.attempts import version_observer
from school_lab.retry import RetryPolicy
from school_lab.errors import SubmissionError, TransientAnalysisFailure
from school_lab.job_history import AnalysisJob, JobHistory, JobStatus, MemoryHistory, check_key
from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import AnalysisContext, AnalysisReport, Submission

type RunAnalysis = Callable[[Submission, str, AnalysisContext], Awaitable[AnalysisReport]]


class QueueFull(Exception):
    pass


class JobExecutor:
    def __init__(self, analyze: RunAnalysis, concurrency_limit: int, queue_limit: int, timeout: float,
                 history: JobHistory | None = None, *, max_attempts: int = 3) -> None:
        if type(concurrency_limit) is not int or type(queue_limit) is not int or concurrency_limit < 1 or queue_limit < 0:
            raise ValueError("Лимит исполнителей должен быть положительным, размер очереди — неотрицательным")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Время выполнения должно быть положительным и конечным")
        self.retry = RetryPolicy(max_attempts)
        self.analyze = analyze
        self.limit = concurrency_limit
        self.queue_limit = queue_limit
        self.timeout = timeout
        self.history = history if history is not None else MemoryHistory()
        self._storage_error: Exception | None = None
        self._waiting: OrderedDict[str, tuple[Submission, AnalysisContext, RetryPolicy]] = OrderedDict()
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

    def submit(self, submission: Submission, analyzer_id: str, context: AnalysisContext,
               idempotency_key: str | None = None, *, attempts_used: int = 0) -> AnalysisJob:
        if not self._open:
            raise RuntimeError("Исполнитель закрыт")
        job = AnalysisJob(str(uuid4()), submission.submission_id, submission_hash(submission),
                          analyzer_id, stable_hash(context.config_payload()), 1, datetime.now(timezone.utc))
        if idempotency_key is not None:
            if not idempotency_key.strip():
                raise SubmissionError("invalid_key", "idempotency_key", "Требуется непустой ключ запуска")
            previous = self.history.lookup(idempotency_key)
            if previous is not None:
                check_key(previous, job)
                return previous
        if len(self._active) >= self.limit and len(self._waiting) >= self.queue_limit:
            raise QueueFull("Очередь анализа заполнена")
        retry = RetryPolicy(self.retry.max_attempts - attempts_used)
        job, created = self.history.reserve(job, submission, idempotency_key)
        if not created:
            return job
        self._waiting[job.job_id] = (submission, context, retry)
        self._idle.clear()
        self._dispatch()
        return job

    def _dispatch(self) -> None:
        while self._open and self._waiting and len(self._active) < self.limit:
            key, (submission, context, retry) = self._waiting.popitem(last=False)
            self._active[key] = asyncio.create_task(self._run(key, submission, context, retry))

    def _finish(self, key: str, status: JobStatus, error: str | None = None,
                report: AnalysisReport | None = None) -> None:
        job = replace(self.get(key), status=status, error=error, finished_at=datetime.now(timezone.utc))
        self.history.update(job, report)

    async def _attempt(self, job: AnalysisJob, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        journal = self.history.attempts
        if journal is None:
            return await self.analyze(submission, job.analyzer_id, context)
        journal.start(job.job_id)
        token = version_observer.set(lambda value: journal.version(job.job_id, value))
        try:
            report = await self.analyze(submission, job.analyzer_id, context)
            journal.version(job.job_id, report.analyzer_version)
            return report
        except TransientAnalysisFailure:
            journal.finish(job.job_id, "failed", "transient", datetime.now(timezone.utc))
            raise
        finally:
            version_observer.reset(token)

    async def _run(self, key: str, submission: Submission, context: AnalysisContext, retry: RetryPolicy) -> None:
        try:
            job = self.get(key)
            if job.status == "cancelled":
                return
            self.history.update(replace(job, status="running", started_at=datetime.now(timezone.utc)))
            deadline = asyncio.timeout(self.timeout)
            try:
                async with deadline:
                    report = await retry.run(lambda: self._attempt(job, submission, context))
            except TimeoutError:
                if not deadline.expired():
                    raise
                self._finish(key, "timed_out", "Истекло время выполнения")
            else:
                self._finish(key, "succeeded", report=report)
        except asyncio.CancelledError:
            self._finish(key, "cancelled")
            raise
        except Exception as exc:
            try:
                if isinstance(exc, TransientAnalysisFailure):
                    message = "Исчерпаны попытки обращения к зависимости анализатора"
                else:
                    message = "Ошибка адаптера анализа"
                self._finish(key, "failed", message)
            except Exception as storage_error:
                self._storage_error = storage_error
        finally:
            del self._active[key]
            self._dispatch()
            if not self._active and not self._waiting:
                self._idle.set()

    def cancel(self, key: str) -> bool:
        job = self.get(key)
        if key not in self._waiting and key not in self._active:
            return False
        if job.status == "pending":
            self._waiting.pop(key, None)
            self._finish(key, "cancelled")
            return True
        if job.status == "running" and not self._active[key].cancelling():
            return self._active[key].cancel()
        return False

    def get(self, key: str) -> AnalysisJob:
        return self.history.job(key)

    def report(self, key: str) -> AnalysisReport | None:
        return self.history.report(key)

    async def wait(self) -> None:
        await self._idle.wait()
        if self._storage_error is not None:
            raise self._storage_error
