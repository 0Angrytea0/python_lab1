import asyncio
import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from school_lab.analyzers import LengthAnalyzer
from school_lab.assignments import load_assignments
from school_lab.errors import SubmissionError
from school_lab.job_history import MemoryHistory
from school_lab.jobs import JobExecutor
from school_lab.models import AnalysisContext, AnalysisReport, Submission
from school_lab.parsing import parse_submission
from school_lab.services import SubmissionService
from school_lab.sqlite_history import SQLiteHistory

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RAW = json.loads((DATA / "submissions.jsonl").read_text(encoding="utf-8").splitlines()[0])
VALUE = parse_submission(RAW)
CTX = AnalysisContext(load_assignments(DATA / "assignments.json")[VALUE.assignment_id])


async def analyze(value: Submission, name: str, ctx: AnalysisContext) -> AnalysisReport:
    return LengthAnalyzer().analyze(value, ctx)


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_store_contract(self) -> None:
        with ExitStack() as stack:
            temp = stack.enter_context(TemporaryDirectory())
            sqlite = stack.enter_context(SQLiteHistory(Path(temp) / "tests.db"))
            for store in (MemoryHistory(), sqlite):
                with self.subTest(repository=type(store).__name__):
                    service = SubmissionService(store)
                    self.assertEqual(service.accept(RAW).status, "accepted")
                    self.assertEqual(service.accept(RAW).status, "duplicate")
                    with self.assertRaises(SubmissionError):
                        service.accept(dict(RAW, text=RAW["text"] + "!"))
                    self.assertEqual(store.get(VALUE.submission_id), VALUE)
                    async with JobExecutor(analyze, 1, 0, 5, store) as executor:
                        first = executor.submit(VALUE, "length", CTX, "key")
                        self.assertEqual(executor.submit(VALUE, "length", CTX, "key"), first)
                        for value, name, ctx in [(VALUE, "template", CTX), (VALUE, "length", replace(CTX, config_version="2")),
                                                 (replace(VALUE, submission_id="other"), "length", CTX)]:
                            with self.assertRaises(SubmissionError) as err:
                                executor.submit(value, name, ctx, "key")
                            self.assertEqual(err.exception.code, "conflict")
                        await executor.wait()
                        self.assertEqual(executor.submit(VALUE, "length", CTX, "key").job_id, first.job_id)
                    self.assertEqual(store.job(first.job_id).status, "succeeded")
                    self.assertEqual(store.report(first.job_id).findings[0].kind, "rubric_feedback")

    async def test_retry_after_failure(self) -> None:
        calls = 0

        async def transient(value: Submission, name: str, ctx: AnalysisContext) -> AnalysisReport:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("Первый запуск прерван")
            return await analyze(value, name, ctx)

        with TemporaryDirectory() as temp, SQLiteHistory(Path(temp) / "tests.db") as store:
            async with JobExecutor(transient, 1, 0, 5, store) as executor:
                first = executor.submit(VALUE, "length", CTX, "key-1")
                await executor.wait()
                self.assertEqual(executor.submit(VALUE, "length", CTX, "key-1").status, "failed")
                second = executor.submit(VALUE, "length", CTX, "key-2")
                await executor.wait()
            self.assertEqual(calls, 2)
            self.assertEqual((first.attempt_no, second.attempt_no), (1, 2))
            self.assertNotEqual(first.job_id, second.job_id)
            self.assertIsNone(store.report(first.job_id))
            self.assertIsNotNone(store.report(second.job_id))

    async def test_rollback_of_status_and_report(self) -> None:
        with TemporaryDirectory() as temp, SQLiteHistory(Path(temp) / "tests.db") as store:
            started = asyncio.Event()
            release = asyncio.Event()

            async def delay(value: Submission, name: str, ctx: AnalysisContext) -> AnalysisReport:
                started.set()
                await release.wait()
                return await analyze(value, name, ctx)

            async with JobExecutor(delay, 1, 0, 5, store) as executor:
                job = executor.submit(VALUE, "length", CTX, "key")
                await asyncio.wait_for(started.wait(), 2)
                running = store.job(job.job_id)
                store.db.execute("CREATE TEMP TRIGGER stop_report BEFORE INSERT ON reports "
                                 "BEGIN SELECT RAISE(ABORT,'write failure'); END")
                end = replace(running, status="succeeded", finished_at=datetime.now(timezone.utc))
                with self.assertRaises(sqlite3.IntegrityError):
                    store.update(end, await analyze(VALUE, "length", CTX))
                self.assertEqual(store.job(job.job_id), running)
                self.assertIsNone(store.report(job.job_id))
                release.set()
                await executor.wait()
                self.assertEqual(store.job(job.job_id).status, "failed")
                self.assertIsNone(store.report(job.job_id))


class PersistentCLITests(unittest.TestCase):
    def setUp(self) -> None:
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "tests.db"

    def cli(self, *args: str, code: int = 0) -> dict:
        run = subprocess.run([sys.executable, "-m", "school_lab", *args, "--db", str(self.path)],
                             cwd=ROOT, timeout=30, encoding="utf-8", capture_output=True)
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def test_submit_analyze_status_and_report_in_separate_processes(self) -> None:
        self.assertEqual(len(self.cli("submit", str(DATA / "submissions.jsonl"))["accepted"]), 12)
        args = ["analyze", "--submission-id", VALUE.submission_id, "--assignments", str(DATA / "assignments.json"),
                "--key", "separate"]
        job = self.cli(*args)
        self.assertEqual(self.cli(*args), job)
        self.assertEqual(self.cli(*args, "--analyzer", "template", code=2)["code"], "conflict")
        self.assertEqual(self.cli("status", job["job_id"])["status"], "succeeded")
        report = self.cli("report", job["job_id"])
        self.assertEqual(report["submission_id"], VALUE.submission_id)
        self.assertEqual(report, self.cli("report", job["job_id"]))
        self.assertEqual(self.cli("status", "missing", code=2)["code"], "not_found")

    def test_crash_recovery_and_live_reader(self) -> None:
        from school_lab.hashing import stable_hash, submission_hash
        from school_lab.job_history import AnalysisJob

        with SQLiteHistory(self.path) as store, store.runner_lock() as owner:
            self.assertTrue(owner)
            for key in ("pending", "running"):
                job = AnalysisJob(key, VALUE.submission_id, submission_hash(VALUE), "length",
                                  stable_hash(CTX.config_payload()), 1, datetime.now(timezone.utc))
                job, _ = store.reserve(job, VALUE, key)
                if key == "running":
                    store.update(replace(job, status="running", started_at=datetime.now(timezone.utc)))
                self.assertEqual(self.cli("status", key)["status"], key)
                replay = self.cli("analyze", "--submission-id", VALUE.submission_id, "--assignments",
                                  str(DATA / "assignments.json"), "--key", key)
                self.assertEqual((replay["job_id"], replay["status"]), (key, key))
            busy = self.cli("analyze", "--submission-id", VALUE.submission_id, "--assignments",
                            str(DATA / "assignments.json"), "--key", "another", code=2)
            self.assertEqual(busy["code"], "busy")
        for key in ("pending", "running"):
            self.assertEqual(self.cli("status", key)["status"], "failed")
            self.assertEqual(self.cli("report", key, code=2)["code"], "no_report")

    def test_abrupt_exit_releases_worker_lock(self) -> None:
        self.cli("submit", str(DATA / "submissions.jsonl"))
        program = """
import asyncio
import os
import sys
from pathlib import Path
from school_lab.assignments import load_assignments
from school_lab.jobs import JobExecutor
from school_lab.models import AnalysisContext
from school_lab.sqlite_history import SQLiteHistory

async def stop(value, name, ctx):
    os._exit(24)

async def run():
    with SQLiteHistory(Path(sys.argv[1])) as store, store.runner_lock() as owner:
        assert owner
        value = store.get("sub-001")
        ctx = AnalysisContext(load_assignments(Path("data/assignments.json"))[value.assignment_id])
        async with JobExecutor(stop, 1, 0, 5, store) as executor:
            job = executor.submit(value, "length", ctx, "stopped")
            print(job.job_id, flush=True)
            await executor.wait()

asyncio.run(run())
"""
        stopped = subprocess.run([sys.executable, "-c", program, str(self.path)], cwd=ROOT, timeout=20,
                                 capture_output=True, encoding="utf-8")
        self.assertEqual(stopped.returncode, 24, stopped.stderr)
        job = self.cli("status", stopped.stdout.strip())
        self.assertEqual(job["status"], "failed")
        self.assertIsNotNone(job["started_at"])
        self.assertEqual(self.cli("report", job["job_id"], code=2)["code"], "no_report")

    def test_persistent_batch_after_submit(self) -> None:
        self.cli("submit", str(DATA / "submissions.jsonl"))
        result = self.cli("batch", str(DATA / "submissions.jsonl"), "--assignments", str(DATA / "assignments.json"),
                          "--concurrency-limit", "1", "--queue-limit", "0", code=1)
        self.assertEqual(len(result["jobs"]), 1)
        self.assertEqual(len(result["errors"]), 11)
        job = result["jobs"][0]
        self.assertEqual(self.cli("report", job["job_id"])["submission_hash"], job["submission_hash"])
