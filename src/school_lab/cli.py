import argparse
import asyncio
from datetime import datetime
import json
import sqlite3
from dataclasses import asdict
from pathlib import Path
from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.plugins import load_plugins
from school_lab.errors import AnalysisFailure, SubmissionError
from school_lab.history_cli import add_history_arguments, persistent_command
from school_lab.job_runner import run_batch
from school_lab.importing import ImportSummary, import_source
from school_lab.models import AnalysisContext
from school_lab.sources import JSONLSource
from school_lab.similarity_search import search


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Приём и анализ учебных сдач")
    commands = parser.add_subparsers(dest="command", required=True)
    importer = commands.add_parser("import", help="Импортировать файлы в один in-memory репозиторий")
    importer.add_argument("files", type=Path, nargs="+")
    analyzer = commands.add_parser("analyze", help="Принять файл и запустить анализаторы")
    analyzer.add_argument("file", type=Path, nargs="?")
    analyzer.add_argument("--assignments", type=Path, required=True)
    analyzer.add_argument("--analyzer", action="append", help="Имя анализатора; можно повторять")
    analyzer.add_argument("--with-declaration", action="store_true", help="Подключить третий анализатор для защиты")
    similarity = commands.add_parser("compare", help="Найти похожие сдачи одного задания")
    similarity.add_argument("file", type=Path)
    similarity.add_argument("--assignments", type=Path, required=True)
    similarity.add_argument("--query", required=True, help="Идентификатор исходной сдачи")
    similarity.add_argument("--top", type=int, default=5)
    similarity.add_argument("--method", choices=("token", "ast"), default="token")
    similarity.add_argument("--corpus", action="store_true", help="Читать записи с исходным кодом в поле source")
    batch = commands.add_parser("batch", help="Запустить пакет заданий анализа",
                                description="Ошибки собираются по заданиям. Остальные задания продолжают работу.")
    batch.add_argument("file", type=Path)
    batch.add_argument("--assignments", type=Path, required=True)
    batch.add_argument("--analyzer", default="length")
    batch.add_argument("--concurrency-limit", type=int, default=3)
    batch.add_argument("--queue-limit", type=int, default=20, help="Число мест для ожидающих заданий")
    batch.add_argument("--timeout", type=float, default=10, help="Время выполнения одного задания в секундах")
    batch.add_argument("--max-attempts", type=int, default=3, help="Предел вызовов анализатора на задание")
    add_history_arguments(commands, analyzer, batch)
    args = parser.parse_args(argv)
    app = build_application()
    total = ImportSummary()
    try:
        durable = args.command in {"submit", "status", "report"} or getattr(args, "db", None) is not None
        if args.command == "analyze":
            durable = durable or args.key is not None or args.submission_id is not None
            if not durable and args.max_attempts is not None:
                analyzer.error("--max-attempts применяется при запуске задания с --submission-id и --key")
            if not durable and args.file is None:
                analyzer.error("Требуется файл сдач или --submission-id с ключом запуска")
        if durable:
            try:
                output, code = asyncio.run(persistent_command(args))
            except ValueError as exc:
                raise SubmissionError("invalid_request", "arguments", str(exc)) from exc
            print(json.dumps(output, ensure_ascii=False, indent=2, default=datetime.isoformat))
            return code
        if args.command == "batch":
            try:
                result = asyncio.run(run_batch(app, args.file, args.assignments, args.analyzer,
                                               args.concurrency_limit, args.queue_limit, args.timeout, max_attempts=args.max_attempts))
            except ValueError as exc:
                batch.error(str(exc))
            print(json.dumps(result, ensure_ascii=False, indent=2, default=datetime.isoformat))
            return int(bool(result["errors"]) or any(job["status"] != "succeeded" for job in result["jobs"]))
        if args.command == "compare":
            result = search(args.file, args.assignments, args.query, args.top, args.method, args.corpus)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return int(bool(result["input_errors"]))
        assignments = load_assignments(args.assignments) if args.command == "analyze" else {}
        paths = args.files if args.command == "import" else [args.file]
        for path in paths:
            summary = import_source(JSONLSource(path), app.submissions)
            total.accepted.extend(summary.accepted)
            total.duplicate.extend(summary.duplicate)
            total.errors.extend({"source": str(path), **e} for e in summary.errors)
        output = total.to_dict()
        failed = bool(total.errors)
        if args.command == "analyze":
            if args.with_declaration:
                load_plugins(app.registry)
            names = args.analyzer or ["length", "template"]
            if args.with_declaration and "declaration" not in names:
                names = [*names, "declaration"]
            reports: list[dict[str, object]] = []
            errors: list[dict[str, str]] = []
            for submission_id in dict.fromkeys(total.accepted + total.duplicate):
                value = app.repository.get(submission_id)
                assert value is not None
                for name in names:
                    try:
                        if value.assignment_id not in assignments:
                            raise AnalysisFailure("Не найдены требования задания")
                        report = app.analysis.run(submission_id, name, AnalysisContext(assignments[value.assignment_id]))
                    except AnalysisFailure as exc:
                        errors.append({"code": "analysis_error", "field": "analyzer", "message": str(exc),
                                       "submission_id": submission_id, "analyzer_id": name})
                    else:
                        reports.append(asdict(report))
            output = {"import": output, "reports": reports, "analysis_errors": errors}
            failed = failed or bool(errors)
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return int(failed)
    except AnalysisFailure as exc:
        print(json.dumps({"code": "analysis_error", "field": "plugin", "message": str(exc)}, ensure_ascii=False))
        return 2
    except SubmissionError as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False))
        return 2
    except sqlite3.Error as exc:
        print(json.dumps({"code": "storage_error", "field": "db", "message": str(exc)}, ensure_ascii=False))
        return 2
    except (OSError, UnicodeError) as exc:
        print(json.dumps({"code": "io_error", "field": "file", "message": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
