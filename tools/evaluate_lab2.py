import json
import platform
import tempfile
from dataclasses import asdict
from pathlib import Path

from school_lab.assignments import load_assignments
from school_lab.evaluation import check_split, metrics, select_threshold
from school_lab.hashing import stable_hash
from school_lab.similarity import compare
from school_lab.similarity_search import iter_documents, search
from school_lab.sources import InMemorySource

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/lab2"


def read_rows(names: tuple[str, ...]) -> list[dict]:
    rows = []
    for name in names:
        with (DATA / name).open(encoding="utf-8") as handle:
            rows.extend(json.loads(line) for line in handle if line.strip())
    return rows


def template_demo(threshold: float) -> dict:
    config = json.loads((DATA / "assignments.json").read_text(encoding="utf-8"))
    results = {}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "assignments.json"
        task = next(item for item in config if item["assignment_id"] == "template-example")
        template = task["allowed_template"]
        for version, value in (("template-v1", ""), ("template-v2", template)):
            task["allowed_template"] = value
            path.write_text(json.dumps(config), encoding="utf-8")
            output = search(DATA / "diagnostics.jsonl", path, "short_a", 1, corpus=True)
            result = output["top"][0]
            results[version] = {"report_version": version, "config_hash": output["config_hash"],
                                "template": value, "left_id": "short_a", "threshold": threshold,
                                "review_required": result["score"] >= threshold, **result}
    return results


def main() -> None:
    raw = read_rows(("corpus.jsonl", "diagnostics.jsonl"))
    pairs = read_rows(("corpus_pairs.jsonl", "additional_pairs.jsonl"))
    docs = {row["submission_id"]: row for row in raw}
    if len(docs) != len(raw):
        raise ValueError("Повтор идентификатора")
    families = check_split(docs, pairs)
    assignments = load_assignments(DATA / "assignments.json")
    results = {"corpus_hash": stable_hash(raw), "pairs_hash": stable_hash(pairs), "python": platform.python_version(),
               "seed": 42, "config_hash": stable_hash([asdict(a) for a in assignments.values()]),
               "split_by_family": families, "unpaired_ids": sorted(set(docs) - {
                   row[key] for row in pairs for key in ("left_id", "right_id")}),
               "methods": {}}
    results["documents"] = {
        sid: {"assignment_id": doc["assignment_id"], "family_id": doc["family_id"],
              "split": families.get(doc["family_id"], "unused"), "parent_id": doc["parent_id"]}
        for sid, doc in docs.items()
    }
    for method in ("token", "ast"):
        errors = []
        with InMemorySource(raw).open() as records:
            index = {d.submission_id: d.features for d in iter_documents(records, assignments, method, True, errors)}
        if errors:
            raise ValueError(errors)
        rows = [{**pair, **asdict(compare(index[pair["left_id"]], index[pair["right_id"]]))} for pair in pairs]
        validation = [row for row in rows if row["split"] == "validation"]
        threshold = select_threshold(validation)
        for row in rows:
            row["review_required"] = None if row["score"] is None else row["score"] >= threshold
        test = [row for row in rows if row["split"] == "test"]
        results["methods"][method] = {"threshold": threshold, "validation": metrics(validation, threshold),
                                     "test": metrics(test, threshold), "rows": rows}
    results["template_demo"] = template_demo(results["methods"]["token"]["threshold"])
    out = ROOT / "results/lab2/quality.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
