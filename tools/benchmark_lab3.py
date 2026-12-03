import json
import platform
import statistics
import time
from concurrent.futures import Executor, Future, ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

from school_lab.assignments import load_assignments
from school_lab.similarity import extract_features

ROOT = Path(__file__).resolve().parents[1]
WORKERS = 3
DELAY = 0.025
CPU_PASSES = 300


def analyze_work(source: str, template: str, workload: str) -> int:
    if workload == "delayed":
        time.sleep(DELAY)
    passes = CPU_PASSES if workload == "cpu" else 1
    count = 0
    for _ in range(passes):
        count += len(extract_features(source, template, "token").locations)
    return count


def measure(samples: list[tuple[str, str]], workload: str, pool_type: type[Executor] | None) -> tuple[dict, list]:
    results = []
    errors = 0
    began = time.perf_counter()
    if pool_type is None:
        for source, template in samples:
            try:
                results.append(analyze_work(source, template, workload))
            except Exception:
                results.append(None)
                errors += 1
    else:
        with pool_type(max_workers=WORKERS) as pool:
            tasks: list[Future] = [pool.submit(analyze_work, source, template, workload) for source, template in samples]
            for task in tasks:
                try:
                    results.append(task.result())
                except Exception:
                    results.append(None)
                    errors += 1
    elapsed = time.perf_counter() - began
    return {"wall_seconds": elapsed, "completed_per_second": (len(samples) - errors) / elapsed,
            "errors": errors}, results


def main() -> None:
    data = ROOT / "data/lab2"
    tasks = load_assignments(data / "assignments.json")
    rows = [json.loads(line) for line in (data / "corpus.jsonl").read_text(encoding="utf-8").splitlines()][:20]
    samples = [(row["source"], tasks[row["assignment_id"]].allowed_template) for row in rows]
    output = {"python": platform.python_version(), "platform": platform.platform(),
              "workers": WORKERS, "delay_seconds": DELAY, "cpu_passes": CPU_PASSES,
              "submission_ids": [r["submission_id"] for r in rows], "includes_pool_startup": True, "runs": []}
    for workload, parallel in (("delayed", ThreadPoolExecutor), ("cpu", ProcessPoolExecutor)):
        reference = None
        for pool in (None, parallel):
            runs = []
            for _ in range(3):
                stats, values = measure(samples, workload, pool)
                if reference is None:
                    reference = values
                if reference != values or stats["errors"]:
                    raise ValueError(f"Ошибка проверки результатов режима {workload}: {stats}")
                runs.append(stats)
            output["runs"].append({"workload": workload, "mode": pool.__name__ if pool else "sequential",
                                   "measurements": runs,
                                   "median_seconds": statistics.median(r["wall_seconds"] for r in runs),
                                   "median_per_second": statistics.median(r["completed_per_second"] for r in runs)})
    target = ROOT / "results/lab3/benchmark.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
