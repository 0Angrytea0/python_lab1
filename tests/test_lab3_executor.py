import asyncio
import json
import multiprocessing
import subprocess
import sys
import threading
import unittest
from dataclasses import replace
from pathlib import Path

from school_lab.analyzers import LengthAnalyzer
from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.hashing import stable_hash, submission_hash
from school_lab.jobs import JobExecutor, QueueFull
from school_lab.job_runner import ProcessAnalyzer, run_batch
from school_lab.models import AnalysisContext, AnalysisReport, Submission
from school_lab.parsing import parse_submission

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RAW = json.loads((DATA / "submissions.jsonl").read_text(encoding="utf-8").splitlines()[0])
VALUE = parse_submission(RAW)
CONTEXT = AnalysisContext(load_assignments(DATA / "assignments.json")[VALUE.assignment_id])


class ControlledAnalyzer:
    def __init__(self, target: int = 1) -> None:
        self.target = target
        self.ready = asyncio.Event()
        self.release = asyncio.Event()
        self.active = self.peak = 0

    async def __call__(self, submission: Submission, name: str, ctx: AnalysisContext) -> AnalysisReport:
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.active == self.target:
                self.ready.set()
            if name == "broken":
                raise ValueError("Ошибка адаптера")
            if name == "adapter-timeout":
                raise TimeoutError("Источник недоступен")
            if name == "delayed":
                await self.release.wait()
            return replace(LengthAnalyzer().analyze(submission, ctx), analyzer_id=name)
        finally:
            self.active -= 1


class BlockingAnalyzer(LengthAnalyzer):
    analyzer_id = "blocked"

    def __init__(self, started) -> None:
        self.started = started

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        self.started.set()
        threading.Event().wait()
        return super().analyze(submission, context)


class ExecutorTests(unittest.IsolatedAsyncioTestCase):
    async def test_twenty_jobs_and_limit_three(self) -> None:
        adapter = ControlledAnalyzer(3)
        async with JobExecutor(adapter, 3, 17, 5) as executor:
            jobs = [executor.submit(VALUE, "delayed", CONTEXT) for _ in range(20)]
            self.assertEqual(len({j.job_id for j in jobs}), 20)
            await asyncio.wait_for(adapter.ready.wait(), 2)
            self.assertEqual(sum(executor.get(j.job_id).status == "running" for j in jobs), 3)
            self.assertEqual(sum(executor.get(j.job_id).status == "pending" for j in jobs), 17)
            adapter.release.set()
            await executor.wait()
            for item in jobs:
                job = executor.get(item.job_id)
                self.assertEqual(job.status, "succeeded")
                self.assertEqual(job.submission_hash, submission_hash(VALUE))
                self.assertEqual(job.config_hash, stable_hash(CONTEXT.config_payload()))
                self.assertEqual(job.attempt_no, 1)
                self.assertLessEqual(job.created_at, job.started_at)
                self.assertLessEqual(job.started_at, job.finished_at)
                self.assertEqual(executor.report(item.job_id).submission_id, VALUE.submission_id)
        self.assertEqual((adapter.active, adapter.peak), (0, 3))

    async def test_queue_full_and_pending_cancellation(self) -> None:
        adapter = ControlledAnalyzer()
        async with JobExecutor(adapter, 1, 1, 5) as executor:
            first = executor.submit(VALUE, "delayed", CONTEXT)
            await asyncio.wait_for(adapter.ready.wait(), 2)
            second = executor.submit(VALUE, "delayed", CONTEXT)
            with self.assertRaises(QueueFull):
                executor.submit(VALUE, "delayed", CONTEXT)
            self.assertTrue(executor.cancel(second.job_id))
            last = executor.submit(VALUE, "delayed", CONTEXT)
            self.assertTrue(executor.cancel(first.job_id))
            adapter.release.set()
            await executor.wait()
            self.assertEqual(executor.get(first.job_id).status, "cancelled")
            self.assertIsNone(executor.get(second.job_id).started_at)
            self.assertEqual(executor.get(second.job_id).status, "cancelled")
            self.assertEqual(executor.get(last.job_id).status, "succeeded")
            self.assertFalse(executor.cancel(first.job_id))
            self.assertIsNone(executor.report(first.job_id))

    async def test_deadline_and_failure_preserve_other_results(self) -> None:
        adapter = ControlledAnalyzer()
        async with JobExecutor(adapter, 1, 4, 0.1) as executor:
            ids = [executor.submit(VALUE, name, CONTEXT).job_id
                   for name in ("delayed", "broken", "adapter-timeout", "length")]
            await asyncio.wait_for(executor.wait(), 3)
            self.assertEqual([executor.get(key).status for key in ids], ["timed_out", "failed", "failed", "succeeded"])
            self.assertIn("Ошибка адаптера", executor.get(ids[1]).error)
            self.assertIsNone(executor.report(ids[0]))
            self.assertIsNotNone(executor.report(ids[-1]))
        self.assertEqual(adapter.active, 0)

    async def test_exit_with_running_and_unstarted_jobs(self) -> None:
        adapter = ControlledAnalyzer()
        async with JobExecutor(adapter, 1, 1, 5) as executor:
            first = executor.submit(VALUE, "delayed", CONTEXT)
            await asyncio.wait_for(adapter.ready.wait(), 2)
            second = executor.submit(VALUE, "delayed", CONTEXT)
        self.assertEqual([executor.get(j.job_id).status for j in (first, second)], ["cancelled", "cancelled"])
        self.assertEqual(adapter.active, 0)
        with self.assertRaises(RuntimeError):
            executor.submit(VALUE, "delayed", CONTEXT)

    async def test_stops_blocked_sync_process_and_runs_next_job(self) -> None:
        app = build_application()
        ctx = multiprocessing.get_context("spawn")
        started = ctx.Event()
        before = {p.pid for p in multiprocessing.active_children()}
        registry = app.registry
        registry.register("blocked", lambda: BlockingAnalyzer(started))
        async with JobExecutor(ProcessAnalyzer(registry), 1, 1, 15) as executor:
            first = executor.submit(VALUE, "blocked", CONTEXT)
            following = executor.submit(VALUE, "length", CONTEXT)
            self.assertTrue(await asyncio.to_thread(started.wait, 8))
            self.assertTrue(executor.cancel(first.job_id))
            await asyncio.wait_for(executor.wait(), 8)
            self.assertEqual(executor.get(first.job_id).status, "cancelled")
            self.assertEqual(executor.get(following.job_id).status, "succeeded")
            self.assertIsNone(executor.report(first.job_id))
        self.assertFalse({p.pid for p in multiprocessing.active_children()} - before)

    async def test_deadline_reaps_sync_worker(self) -> None:
        registry = build_application().registry
        started = multiprocessing.get_context("spawn").Event()
        registry.register("blocked", lambda: BlockingAnalyzer(started))
        before = {p.pid for p in multiprocessing.active_children()}
        async with JobExecutor(ProcessAnalyzer(registry), 1, 0, 3) as executor:
            job = executor.submit(VALUE, "blocked", CONTEXT)
            await asyncio.wait_for(executor.wait(), 10)
            self.assertTrue(started.is_set())
            self.assertEqual(executor.get(job.job_id).status, "timed_out")
            self.assertIsNone(executor.report(job.job_id))
        self.assertFalse({p.pid for p in multiprocessing.active_children()} - before)

    async def test_overflow_preserves_accepted_submissions(self) -> None:
        app = build_application()
        result = await run_batch(app, DATA / "submissions.jsonl", DATA / "assignments.json", "length", 1, 0, 10)
        self.assertEqual(len(result["jobs"]), 1)
        self.assertEqual(result["jobs"][0]["status"], "succeeded")
        self.assertEqual(len(result["errors"]), 11)
        for error in result["errors"]:
            self.assertEqual(error["code"], "queue_full")
            self.assertIsNotNone(app.repository.get(error["submission_id"]))

    def test_batch_cli_collects_errors(self) -> None:
        result = subprocess.run([sys.executable, "-m", "school_lab", "batch", str(DATA / "mixed.jsonl"),
                                 "--assignments", str(DATA / "assignments.json")], cwd=ROOT, timeout=30,
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 1, result.stderr)
        output = json.loads(result.stdout)
        self.assertEqual([job["status"] for job in output["jobs"]], ["succeeded", "succeeded"])
        self.assertEqual([error["line_no"] for error in output["errors"]], [2, 4, 5])
