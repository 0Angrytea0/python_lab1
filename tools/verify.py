import json
import os
import platform
import re
import statistics
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from school_lab.analyzers import nonempty_line_numbers
from school_lab.application import build_application
from school_lab.assignments import load_assignments
from school_lab.importing import ImportSummary, import_source
from school_lab.models import AnalysisContext
from school_lab.plugins import load_plugins
from school_lab.sources import InMemorySource
from school_lab.timing import timed

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    output = ROOT / "results"
    output.mkdir(exist_ok=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    cases = [
        ("tests", ["-m", "unittest", "discover", "-s", "tests", "-v"], 0),
        ("valid-import", ["-m", "school_lab", "import", "data/submissions.jsonl"], 0),
        ("duplicate-import", ["-m", "school_lab", "import", "data/submissions.jsonl", "data/submissions.jsonl"], 0),
        ("invalid-import", ["-m", "school_lab", "import", "data/invalid_submissions.jsonl"], 1),
        ("mixed-import", ["-m", "school_lab", "import", "data/mixed.jsonl"], 1),
        ("analysis", ["-m", "school_lab", "analyze", "data/submissions.jsonl", "--assignments", "data/assignments.json"], 0),
        ("analysis-with-plugin", ["-m", "school_lab", "analyze", "data/submissions.jsonl", "--assignments", "data/assignments.json", "--with-declaration"], 0),
        ("missing-explanation", ["-m", "school_lab", "analyze", "data/submissions.jsonl", "--assignments", "data/assignments.json", "--analyzer", "missing-explanation"], 0),
        ("unknown-analyzer", ["-m", "school_lab", "analyze", "data/submissions.jsonl", "--assignments", "data/assignments.json", "--analyzer", "unknown"], 1),
    ]
    checks = {}; outputs = {}
    for name, args, expected in cases:
        result = subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")
        suffix = ".txt" if name == "tests" else ".json"
        (output / (name + suffix)).write_text(result.stdout + result.stderr, encoding="utf-8")
        checks[name] = {"command": "python " + " ".join(args), "exit_code": result.returncode, "expected_exit_code": expected}
        if result.returncode != expected: raise RuntimeError(f"Не пройдена проверка {name}: {result.stdout}{result.stderr}")
        if name == "tests":
            match = re.search(r"Ran (\d+) tests", result.stderr)
            test_count = int(match.group(1))
        else:
            outputs[name] = json.loads(result.stdout)
    assert len(outputs["valid-import"]["accepted"]) == 12
    assert len(outputs["duplicate-import"]["duplicate"]) == 12
    assert len(outputs["invalid-import"]["errors"]) == 8
    assert [e["line_no"] for e in outputs["mixed-import"]["errors"]] == [2, 4, 5]
    assert len(outputs["analysis"]["reports"]) == 24
    assert len(outputs["analysis-with-plugin"]["reports"]) == 36
    assert len(outputs["missing-explanation"]["reports"]) == 12
    assert len(outputs["unknown-analyzer"]["analysis_errors"]) == 12
    values = [json.loads(s) for s in (ROOT / "data/submissions.jsonl").read_text(encoding="utf-8").splitlines()]
    source = InMemorySource(values)
    app = build_application()
    first = import_source(source, app.submissions)
    second = import_source(source, app.submissions)
    names = ("length", "template")
    ctx = AnalysisContext(load_assignments(ROOT / "data/assignments.json")["assignment-01"])
    count = 0
    template_matches = 0
    for sid in first.accepted:
        for name in names:
            report = app.analysis.run(sid, name, ctx)
            count += 1
            if name == "template" and report.findings[0].evidence: template_matches += 1
    measurements = []
    @timed(measurements.append)
    def import_once() -> ImportSummary:
        fresh = build_application()
        return import_source(source, fresh.submissions)
    for _ in range(50): import_once()
    analysis_times = []
    for _ in range(50):
        start = perf_counter()
        for sid in first.accepted:
            for name in names: app.analysis.run(sid, name, ctx)
        analysis_times.append((perf_counter() - start) * 1000)

    text = values[0]["code"]
    timer_values = []
    wrapped = timed(timer_values.append)(nonempty_line_numbers)
    plain_batches = []; wrapped_batches = []
    for _ in range(7):
        start = perf_counter()
        for _ in range(10_000): nonempty_line_numbers(text)
        plain_batches.append((perf_counter() - start) * 1000 / 10_000)
        start = perf_counter()
        for _ in range(10_000): wrapped(text)
        wrapped_batches.append((perf_counter() - start) * 1000 / 10_000)
    result = {
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "executable": sys.executable},
        "test_count": test_count,
        "checks": checks,
        "end_to_end": {"accepted": len(first.accepted), "duplicate": len(second.duplicate),
                       "reports": count, "reports_with_plugin": len(outputs["analysis-with-plugin"]["reports"]),
                       "submissions_with_allowed_template": template_matches},
        "measurements": {
            "corpus_records": len(values), "repeats": 50,
            "import_12_median_ms": statistics.median(m.duration_ms for m in measurements),
            "analyze_24_median_ms": statistics.median(analysis_times),
            "plain_count_median_ms_per_call": statistics.median(plain_batches),
            "timed_count_median_ms_per_call": statistics.median(wrapped_batches),
            "timer_batches": 7, "calls_per_batch": 10_000,
            "import_samples": [asdict(m) for m in measurements],
            "analysis_samples_ms": analysis_times,
            "plain_batches_ms_per_call": plain_batches,
            "timed_batches_ms_per_call": wrapped_batches,
        },
    }
    (output / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"test_count": test_count, "end_to_end": result["end_to_end"],
                      "import_median_ms": result["measurements"]["import_12_median_ms"],
                      "analysis_median_ms": result["measurements"]["analyze_24_median_ms"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
