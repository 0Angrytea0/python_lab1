import asyncio
import json
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from school_lab.analyzers import LengthAnalyzer
from school_lab.application import build_application
from school_lab.errors import AnalysisFailure, TransientAnalysisFailure
from school_lab.job_runner import run_batch
from school_lab.sqlite_history import SQLiteHistory
from test_lab3_executor import DATA, ROOT, VALUE


class FaultyAnalyzer(LengthAnalyzer):
    analyzer_id = "fault-test"

    def analyze(self, submission, context):
        if submission.submission_id == VALUE.submission_id:
            raise TransientAnalysisFailure("TEST_TOKEN_3482")
        if submission.submission_id == "sub-002":
            raise AnalysisFailure(submission.code)
        return super().analyze(submission, context)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "history.sqlite"
        self.source = Path(temp.name) / "input.jsonl"
        self.rows = (DATA / "submissions.jsonl").read_text(encoding="utf-8").splitlines()
        self.source.write_text(self.rows[0] + "\n", encoding="utf-8")
        self.args = ["batch", str(self.source), "--db", str(self.db), "--assignments", str(DATA / "assignments.json"),
                     "--resume-key", "private-batch-key", "--max-attempts", "2"]

    def invoke(self, args, expected=0):
        result = subprocess.run([sys.executable, *args], cwd=ROOT, timeout=30, encoding="utf-8", capture_output=True)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return json.loads(result.stdout) if result.stdout else None

    def stop(self, phase):
        program = """
import os
import sys
from school_lab.cli import main
from school_lab.sqlite_history import SQLiteHistory

phase = sys.argv.pop(1)
save = SQLiteHistory.update

def interrupted(store, job, report=None):
    if report is not None and phase == "before":
        os._exit(24)
    save(store, job, report)
    if report is not None and phase == "after":
        os._exit(25)

SQLiteHistory.update = interrupted
raise SystemExit(main(sys.argv[1:]))
"""
        self.invoke(["-c", program, phase, *self.args], 24 if phase == "before" else 25)

    def test_exit_before_save(self):
        self.stop("before")
        with SQLiteHistory(self.db) as store:
            first, status = store.db.execute("SELECT job_id,status FROM jobs").fetchone()
            self.assertEqual(status, "running")
            self.assertIsNone(store.report(first))
        result = self.invoke(["-m", "school_lab", *self.args])
        second = result["jobs"][0]
        self.assertNotEqual(second["job_id"], first)
        self.assertEqual(second["status"], "succeeded")
        summary = self.invoke(["-m", "school_lab", "diagnostics", "--db", str(self.db)])
        self.assertEqual(summary["job_statuses"], {"failed": 1, "succeeded": 1})
        self.assertEqual(summary["retries"], 1)
        events = summary["attempts"]
        self.assertEqual([e["attempt_no"] for e in events], [1, 2])
        self.assertEqual([e["error_code"] for e in events], ["worker_exit", None])
        self.assertEqual(events[0]["correlation_id"], events[1]["correlation_id"])
        self.assertTrue(all(e["analyzer_version"] == "1.0" for e in events))
        self.assertEqual(result, self.invoke(["-m", "school_lab", *self.args]))

    def test_exit_after_save_and_repeated_write(self):
        self.stop("after")
        with SQLiteHistory(self.db) as store:
            job_id, = store.db.execute("SELECT job_id FROM reports").fetchone()
            job, report = store.job(job_id), store.report(job_id)
            store.update(job, report)
            with self.assertRaises(ValueError):
                store.update(job, replace(report, report_id="other"))
        result = self.invoke(["-m", "school_lab", *self.args])
        self.assertEqual(result["jobs"][0]["job_id"], job_id)
        with SQLiteHistory(self.db) as store:
            self.assertEqual(store.report(job_id), report)
            self.assertEqual(store.attempts.count(job_id), 1)
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM reports").fetchone()[0], 1)
            self.assertEqual(store.attempts.diagnostics()["retries"], 0)

    def test_two_interruptions_exhaust_the_limit(self):
        self.stop("before")
        self.stop("before")
        result = self.invoke(["-m", "school_lab", *self.args], 1)
        self.assertEqual(result["jobs"][0]["status"], "failed")
        with SQLiteHistory(self.db) as store:
            self.assertEqual(store.attempts.diagnostics()["job_statuses"], {"failed": 2})
            self.assertEqual(store.db.execute("SELECT COUNT(*) FROM reports").fetchone()[0], 0)

    def test_plugin_errors_do_not_stop_batch_or_expose_input(self):
        self.source.write_text("\n".join(self.rows[:3]) + "\n", encoding="utf-8")
        with SQLiteHistory(self.db) as store:
            app = build_application(store)
            app.registry.register("fault-test", FaultyAnalyzer)
            args = (app, self.source, DATA / "assignments.json", "fault-test", 1, 2, 10, store, 2, "private-batch-key")
            first = asyncio.run(run_batch(*args))
            self.assertEqual(first, asyncio.run(run_batch(*args)))
            statuses = [j["status"] for j in first["jobs"]]
            self.assertEqual(statuses, ["failed", "failed", "succeeded"])
            summary = store.attempts.diagnostics()
            self.assertEqual(summary["retries"], 1)
            self.assertEqual([e["error_code"] for e in summary["attempts"]], ["transient", "transient", "permanent", None])
            self.assertTrue(all(e["duration_ms"] >= 0 for e in summary["attempts"]))
            output = json.dumps(summary, ensure_ascii=False)
            for hidden in ("private-batch-key", "TEST_TOKEN_3482", json.loads(self.rows[1])["code"], VALUE.text):
                self.assertNotIn(hidden, output)
