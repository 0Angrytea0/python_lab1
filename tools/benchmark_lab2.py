import cProfile
import gc
import json
import platform
import pstats
import random
import statistics
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path

from school_lab.assignments import load_assignments
from school_lab.models import Assignment
from school_lab.similarity_search import Document, iter_documents
from school_lab.sources import JSONLSource

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "lab2"
SEED = 42


def load_file(path: Path, size: int) -> None:
    rows = [json.loads(line) for line in (DATA / "corpus.jsonl").read_text(encoding="utf-8").splitlines()]
    rng = random.Random(SEED)
    with path.open("w", encoding="utf-8") as handle:
        for i in range(size):
            row = dict(rng.choice(rows), submission_id=f"load-{i}")
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def index(path: Path, assignments: dict[str, Assignment], capacity: int) -> dict[str, Document]:
    errors = []
    with JSONLSource(path).open() as records:
        docs = {doc.submission_id: doc for doc in iter_documents(records, assignments, "token", True, errors, capacity)}
    if errors:
        raise ValueError(errors[0])
    return docs


def measure(path: Path, assignments: dict[str, Assignment], capacity: int, size: int) -> dict:
    times, peaks = [], []
    for _ in range(3):
        gc.collect()
        start = time.perf_counter()
        docs = index(path, assignments, capacity)
        times.append(time.perf_counter() - start)
        if len(docs) != size:
            raise ValueError("Неполный индекс")
        del docs
        gc.collect()
        tracemalloc.start()
        try:
            docs = index(path, assignments, capacity)
            peaks.append(tracemalloc.get_traced_memory()[1])
        finally:
            tracemalloc.stop()
        del docs
    return {"size": size, "cache_size": capacity, "seconds": times, "peak_bytes": peaks,
            "median_seconds": statistics.median(times), "median_peak_bytes": statistics.median(peaks)}


def profile(path: Path, assignments: dict[str, Assignment], capacity: int) -> list[dict]:
    profiler = cProfile.Profile()
    profiler.runcall(index, path, assignments, capacity)
    stats = pstats.Stats(profiler).stats
    return [{"function": key[2], "calls": value[1], "cumulative_seconds": value[3]}
            for key, value in stats.items() if key[2] in {"index", "extract_features", "token_features"}]


def main() -> None:
    assignments = load_assignments(DATA / "assignments.json")
    results = {"seed": SEED, "python": sys.version, "platform": platform.platform(),
               "cpu": platform.processor(), "method": "token", "runs": [], "profiles_1000": {}}
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "load.jsonl"
        for size in (100, 1000, 5000):
            load_file(path, size)
            if index(path, assignments, 0) != index(path, assignments, 32):
                raise ValueError("Индекс изменился после оптимизации")
            for capacity in (0, 32):
                if size == 1000:
                    results["profiles_1000"][str(capacity)] = profile(path, assignments, capacity)
                results["runs"].append(measure(path, assignments, capacity, size))
    out = ROOT / "results/lab2/benchmark.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
