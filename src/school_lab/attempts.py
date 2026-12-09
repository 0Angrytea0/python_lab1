import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from contextvars import ContextVar
from datetime import datetime, timezone

version_observer: ContextVar[Callable[[str], None] | None] = ContextVar("version_observer", default=None)

INTERRUPTED = "Предыдущий исполнитель завершился до сохранения результата"


class AttemptJournal:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db

    def count(self, job_id: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM attempts WHERE job_id=?", (job_id,)).fetchone()[0]

    def start(self, job_id: str) -> None:
        self.db.execute("INSERT INTO attempts(job_id,attempt_no,started_at,status) VALUES (?,?,?,'running')",
                        (job_id, self.count(job_id) + 1, datetime.now(timezone.utc).isoformat()))

    def version(self, job_id: str, version: str) -> None:
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,3}(?:(?:a|b|rc)[0-9]+)?", version):
            self.db.execute("UPDATE attempts SET analyzer_version=? WHERE job_id=? AND status='running'",
                            (version, job_id))

    def finish(self, job_id: str, status: str, code: str | None, end: datetime) -> None:
        self.db.execute("UPDATE attempts SET status=?,error_code=?,finished_at=? WHERE job_id=? AND status='running'",
                        (status, code, end.isoformat(), job_id))

    def diagnostics(self) -> dict:
        jobs = dict(self.db.execute("SELECT status,COUNT(*) FROM jobs GROUP BY status"))
        rows = self.db.execute(
            "SELECT j.request_key,a.* FROM attempts a JOIN jobs j USING(job_id) ORDER BY a.started_at,a.job_id,a.attempt_no")
        events = []
        calls = Counter()
        elapsed = []
        for row in rows:
            key = row["request_key"] or ""
            batch = re.fullmatch(r"batch/([a-f0-9]{64})/[0-9]+", key)
            correlation = batch[1] if batch else row["job_id"]
            calls[correlation] += 1
            duration = None
            if row["finished_at"]:
                delta = datetime.fromisoformat(row["finished_at"]) - datetime.fromisoformat(row["started_at"])
                duration = max(0, round(delta.total_seconds() * 1000))
                elapsed.append(duration)
            events.append({"correlation_id": correlation, "job_id": row["job_id"], "attempt_no": calls[correlation],
                           "status": row["status"], "duration_ms": duration, "error_code": row["error_code"],
                           "analyzer_version": row["analyzer_version"]})
        return {"job_statuses": jobs, "retries": sum(n - 1 for n in calls.values()),
                "mean_attempt_ms": round(sum(elapsed) / len(elapsed), 1) if elapsed else None,
                "max_attempt_ms": max(elapsed, default=None), "attempts": events}
