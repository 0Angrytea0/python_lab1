import asyncio
import multiprocessing
from contextlib import nullcontext
from dataclasses import asdict
from multiprocessing.connection import Connection, wait
from pathlib import Path

from school_lab.attempts import INTERRUPTED, version_observer
from school_lab.hashing import stable_hash
from school_lab.job_history import AnalysisJob
from school_lab.application import Application
from school_lab.assignments import load_assignments
from school_lab.contracts import Analyzer
from school_lab.errors import AnalysisFailure, SubmissionError, TransientAnalysisFailure
from school_lab.jobs import JobExecutor, QueueFull
from school_lab.models import AnalysisContext, AnalysisReport, Submission
from school_lab.registry import AnalyzerRegistry
from school_lab.services import analyze_checked
from school_lab.sqlite_history import SQLiteHistory
from school_lab.sources import JSONLSource


def _analyze(sender: Connection, analyzer: Analyzer, submission: Submission, context: AnalysisContext) -> None:
    with sender:
        try:
            report = analyze_checked(analyzer, submission, context)
            sender.send(("ok", report))
        except TransientAnalysisFailure:
            sender.send(("transient", "Зависимость анализатора временно недоступна"))
        except Exception:
            sender.send(("permanent", "Ошибка адаптера анализа"))


def _receive(receiver: Connection, sentinel: int) -> tuple[str, AnalysisReport | str]:
    result = receiver.recv()
    wait([sentinel])
    return result


class ProcessAnalyzer:
    def __init__(self, registry: AnalyzerRegistry) -> None:
        self.registry = registry
        self.processes = multiprocessing.get_context("spawn")

    async def __call__(self, submission: Submission, name: str, context: AnalysisContext) -> AnalysisReport:
        analyzer = self.registry.create(name)
        observe_version = version_observer.get()
        if observe_version is not None:
            observe_version(analyzer.analyzer_version)
        receiver, sender = self.processes.Pipe(duplex=False)
        process = self.processes.Process(target=_analyze, args=(sender, analyzer, submission, context))
        reader = None
        try:
            process.start()
            sender.close()
            reader = asyncio.create_task(asyncio.to_thread(_receive, receiver, process.sentinel))
            status, result = await asyncio.shield(reader)
            if status == "transient":
                raise TransientAnalysisFailure(result)
            if status != "ok":
                raise AnalysisFailure(result)
            return result
        except EOFError as exc:
            raise AnalysisFailure("Рабочий процесс завершился без отчёта") from exc
        finally:
            sender.close()
            if process.pid is not None:
                if process.is_alive():
                    process.kill()
                process.join()
            if reader is not None:
                await asyncio.gather(reader, return_exceptions=True)
            receiver.close()
            process.close()


def submit_batch_job(executor: JobExecutor, history: SQLiteHistory, batch_id: str, submission: Submission,
                     name: str, context: AnalysisContext) -> AnalysisJob:
    correlation = stable_hash([batch_id, submission.submission_id])
    generation = 1
    used = 0
    while True:
        key = f"batch/{correlation}/{generation}"
        job = executor.submit(submission, name, context, key, attempts_used=used)
        if job.status != "failed" or job.error != INTERRUPTED:
            return job
        used += history.attempts.count(job.job_id)
        generation += 1
        if used >= executor.retry.max_attempts and history.lookup(f"batch/{correlation}/{generation}") is None:
            return job


async def run_batch(app: Application, path: Path, assignment_path: Path, name: str,
                    concurrency_limit: int, queue_limit: int, timeout: float, history: SQLiteHistory | None = None,
                    max_attempts: int = 3, resume_key: str | None = None) -> dict:
    if resume_key is not None and (not resume_key.strip() or history is None):
        raise ValueError("Для продолжения пакета нужны непустой ключ и база данных")
    batch_id = resume_key or stable_hash([str(path.resolve()), name])
    assignments = load_assignments(assignment_path)
    jobs = []
    errors = []
    accepted = []
    seen: set[str] = set()
    executor = JobExecutor(ProcessAnalyzer(app.registry), concurrency_limit, queue_limit, timeout, history, max_attempts=max_attempts)
    async with executor:
        with JSONLSource(path).open() as records:
            for record in records:
                try:
                    if record.error is not None:
                        raise record.error
                    with history.transaction() if history is not None else nullcontext():
                        entry = app.submissions.accept(record.raw)
                    if entry.submission_id in seen:
                        continue
                    seen.add(entry.submission_id)
                    submission = entry.submission
                    accepted.append(submission.submission_id)
                    if submission.assignment_id not in assignments:
                        raise SubmissionError("unknown_assignment", "assignment_id", "Описание задания отсутствует")
                    context = AnalysisContext(assignments[submission.assignment_id])
                    if history is None:
                        job = executor.submit(submission, name, context)
                    else:
                        job = submit_batch_job(executor, history, batch_id, submission, name, context)
                    jobs.append(job.job_id)
                except SubmissionError as exc:
                    errors.append({"line_no": record.line_no, **exc.to_dict()})
                except QueueFull as exc:
                    errors.append({"line_no": record.line_no, "submission_id": submission.submission_id,
                                   "code": "queue_full", "message": str(exc)})
        await executor.wait()
    return {"accepted": accepted, "jobs": [asdict(executor.get(key)) for key in jobs], "errors": errors}
