import asyncio
import json
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

from school_lab.analyzers import LengthAnalyzer
from school_lab.assignments import load_assignments
from school_lab.jobs import JobExecutor
from school_lab.models import AnalysisContext, AnalysisReport, Submission
from school_lab.sqlite_history import SQLiteHistory

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def cli(path: Path, *args: str, expected: int = 0) -> dict:
    run = subprocess.run([sys.executable, "-m", "school_lab", *args, "--db", str(path)], cwd=ROOT,
                         capture_output=True, encoding="utf-8", timeout=30)
    if run.returncode != expected:
        raise RuntimeError(run.stdout + run.stderr)
    return json.loads(run.stdout)


async def demonstrate(path: Path) -> dict:
    accepted = cli(path, "submit", str(DATA / "submissions.jsonl"))
    args = ("analyze", "--submission-id", "sub-001", "--assignments", str(DATA / "assignments.json"),
            "--key", "run-001")
    first = cli(path, *args)
    repeated = cli(path, *args)
    conflict = cli(path, *args, "--analyzer", "template", expected=2)
    opened = cli(path, "report", first["job_id"])
    assert first == repeated and conflict["code"] == "conflict"
    assert opened == cli(path, "report", first["job_id"])

    with SQLiteHistory(path) as store, store.runner_lock() as owner:
        if not owner:
            raise RuntimeError("Временная база уже занята")
        value = store.get("sub-002")
        ctx = AnalysisContext(load_assignments(DATA / "assignments.json")[value.assignment_id])
        started = asyncio.Event()
        release = asyncio.Event()

        async def delayed(submission: Submission, name: str, context: AnalysisContext) -> AnalysisReport:
            started.set()
            await release.wait()
            return LengthAnalyzer().analyze(submission, context)

        async with JobExecutor(delayed, 1, 0, 15, store) as executor:
            cancel_job = executor.submit(value, "length", ctx, "cancel")
            await asyncio.wait_for(started.wait(), 3)
            live = cli(path, "status", cancel_job.job_id)
            assert live["status"] == "running"
            assert executor.cancel(cancel_job.job_id)
            await executor.wait()
            cancelled = store.job(cancel_job.job_id)
            assert cancelled.status == "cancelled" and store.report(cancel_job.job_id) is None

            started.clear()
            value = store.get("sub-003")
            broken = executor.submit(value, "length", ctx, "write-1")
            await asyncio.wait_for(started.wait(), 3)
            running = store.job(broken.job_id)
            report = LengthAnalyzer().analyze(value, ctx)
            store.db.execute("CREATE TEMP TRIGGER reject_report BEFORE INSERT ON reports "
                             "BEGIN SELECT RAISE(ABORT,'write failure'); END")
            try:
                store.update(replace(running, status="succeeded", finished_at=datetime.now(timezone.utc)), report)
            except sqlite3.IntegrityError as exc:
                write_error = str(exc)
            else:
                raise RuntimeError("Ожидался откат записи")
            rollback = {"error": write_error, "previous_status": running.status,
                        "status_after_rollback": store.job(broken.job_id).status,
                        "report_present": store.report(broken.job_id) is not None}
            assert rollback["status_after_rollback"] == "running" and not rollback["report_present"]
            release.set()
            await executor.wait()
            failed = executor.submit(value, "length", ctx, "write-1")
            assert failed.job_id == broken.job_id and failed.status == "failed"
            store.db.execute("DROP TRIGGER reject_report")
            retry = executor.submit(value, "length", ctx, "write-2")
            await executor.wait()
            retry = store.job(retry.job_id)
            assert retry.status == "succeeded" and retry.attempt_no == failed.attempt_no + 1

    return {"submitted": len(accepted["accepted"]), "job": first, "same_job_on_replay": repeated == first,
            "changed_request": conflict, "status_from_new_process": cli(path, "status", first["job_id"]),
            "report_from_new_process": opened, "cancel": {"job_id": cancel_job.job_id,
            "statuses": [cancel_job.status, live["status"], cancelled.status],
            "report_response": cli(path, "report", cancel_job.job_id, expected=2)},
            "rollback": rollback, "failed_attempt": asdict(failed), "new_attempt": asdict(retry)}


def main() -> None:
    with tempfile.TemporaryDirectory() as temp:
        result = asyncio.run(demonstrate(Path(temp) / "demo.sqlite3"))
    target = ROOT / "results/lab3/defense.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=datetime.isoformat) + "\n",
                      encoding="utf-8")


if __name__ == "__main__":
    main()
