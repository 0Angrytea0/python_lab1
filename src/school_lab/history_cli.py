from argparse import ArgumentParser, Namespace
from dataclasses import asdict
from pathlib import Path

from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.errors import SubmissionError
from school_lab.hashing import stable_hash, submission_hash
from school_lab.importing import import_source
from school_lab.job_runner import ProcessAnalyzer, run_batch
from school_lab.jobs import JobExecutor
from school_lab.models import AnalysisContext
from school_lab.sources import JSONLSource
from school_lab.sqlite_history import SQLiteHistory


def add_history_arguments(commands, analyzer: ArgumentParser, batch: ArgumentParser) -> None:
    submit = commands.add_parser("submit", help="Сохранить сдачи из JSONL")
    submit.add_argument("file", type=Path)
    status = commands.add_parser("status", help="Прочитать состояние задания")
    report = commands.add_parser("report", help="Прочитать сохранённый отчёт")
    for command in (status, report):
        command.add_argument("job_id")
    diagnostics = commands.add_parser("diagnostics", help="Показать попытки, ошибки и время обработки")
    for command in (submit, status, report, diagnostics):
        command.add_argument("--db", type=Path, default=Path("school_lab.sqlite3"))
    for command in (analyzer, batch):
        command.add_argument("--db", type=Path, help="Файл базы данных")
    batch.add_argument("--resume-key", help="Ключ пакета для продолжения обработки с сохранённой позиции")
    analyzer.add_argument("--submission-id", help="Идентификатор сохранённой сдачи")
    analyzer.add_argument("--key", help="Ключ запроса анализа")
    analyzer.add_argument("--max-attempts", type=int, help="Предел вызовов анализатора на задание (по умолчанию 3)")
    analyzer.add_argument("--timeout", type=float, default=10)


async def persistent_command(args: Namespace) -> tuple[dict, int]:
    with SQLiteHistory(args.db or Path("school_lab.sqlite3")) as store:
        app = build_application(store)
        if args.command == "submit":
            with store.transaction():
                result = import_source(JSONLSource(args.file), app.submissions)
            return result.to_dict(), int(bool(result.errors))

        with store.runner_lock() as owner:
            if owner:
                store.recover()
            if args.command == "diagnostics":
                with store.transaction():
                    return store.attempts.diagnostics(), 0
            if args.command in {"status", "report"}:
                try:
                    job = store.job(args.job_id)
                except KeyError:
                    raise SubmissionError("not_found", "job_id", "Задание не найдено") from None
                if args.command == "status":
                    return asdict(job), 0
                report = store.report(job.job_id)
                if report is None:
                    raise SubmissionError("no_report", "job_id", f"Отчёт отсутствует. Статус {job.status}")
                return asdict(report), 0

            if args.command == "analyze":
                if args.file or not args.submission_id or not args.key or not args.key.strip():
                    raise SubmissionError("invalid_request", "analyze", "Для сохранённой сдачи нужны --submission-id и --key")
                if args.with_declaration:
                    from school_lab.plugins import load_plugins
                    load_plugins(app.registry)
                names = args.analyzer or ["length"]
                if len(names) != 1:
                    raise SubmissionError("invalid_request", "analyzer", "Одному ключу соответствует один анализатор")
                submission = store.get(args.submission_id)
                if submission is None:
                    raise SubmissionError("not_found", "submission_id", "Сдача не найдена")
                assignments = load_assignments(args.assignments)
                if submission.assignment_id not in assignments:
                    raise SubmissionError("not_found", "assignment_id", "Отсутствует описание задания")
                ctx = AnalysisContext(assignments[submission.assignment_id])
                previous = store.lookup(args.key)
                if previous is not None:
                    if previous.signature != (submission_hash(submission), names[0], stable_hash(ctx.config_payload())):
                        raise SubmissionError("conflict", "idempotency_key", "Ключ уже связан с другими параметрами анализа")
                    return asdict(previous), int(previous.status in {"failed", "cancelled", "timed_out"})
            if not owner:
                raise SubmissionError("busy", "db", "В этой базе уже работает исполнитель")
            if args.command == "batch":
                result = await run_batch(app, args.file, args.assignments, args.analyzer, args.concurrency_limit,
                                         args.queue_limit, args.timeout, store, args.max_attempts, args.resume_key)
                return result, int(bool(result["errors"]) or any(j["status"] != "succeeded" for j in result["jobs"]))
            limit = args.max_attempts if args.max_attempts is not None else 3
            async with JobExecutor(ProcessAnalyzer(app.registry), 1, 0, args.timeout, store, max_attempts=limit) as executor:
                job = executor.submit(submission, names[0], ctx, args.key)
                await executor.wait()
            job = store.job(job.job_id)
            return asdict(job), int(job.status != "succeeded")
