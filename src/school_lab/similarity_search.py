from collections.abc import Iterator
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

from school_lab.assignments import load_assignments
from school_lab.errors import SubmissionError
from school_lab.hashing import stable_hash, submission_hash
from school_lab.models import Assignment
from school_lab.parsing import parse_submission, require_fields, require_object, require_string
from school_lab.similarity import Features, compare, extract_features
from school_lab.sources import JSONLSource, SourceRecord


@dataclass(frozen=True)
class Document:
    submission_id: str
    student_id: str
    assignment_id: str
    features: Features


def corpus_record(raw: object) -> tuple[str, str, str, str, str]:
    data = require_object(raw, "submission")
    required = frozenset({"submission_id", "student_id", "assignment_id", "family_id", "source"})
    if "parent_id" in data:
        required |= {"parent_id"}
        if data["parent_id"] is not None:
            require_string(data["parent_id"], "parent_id")
    require_fields(data, required)
    require_string(data["family_id"], "family_id")
    return (require_string(data["submission_id"], "submission_id"),
            require_string(data["student_id"], "student_id"),
            require_string(data["assignment_id"], "assignment_id"),
            require_string(data["source"], "source", nonempty=False), stable_hash(data))


def iter_documents(records: Iterator[SourceRecord], assignments: dict[str, Assignment],
                   method: str, corpus: bool, errors: list[dict], cache_size: int = 32) -> Iterator[Document]:
    features_for = lru_cache(maxsize=cache_size)(extract_features) if cache_size else extract_features
    seen: dict[str, str] = {}
    for record in records:
        try:
            if record.error is not None:
                raise record.error
            if corpus:
                sid, student, aid, code, digest = corpus_record(record.raw)
            else:
                submission = parse_submission(record.raw)
                sid, student, aid = submission.submission_id, submission.student_id, submission.assignment_id
                code, digest = submission.code, submission_hash(submission)
            if aid not in assignments:
                raise SubmissionError("unknown_assignment", "assignment_id", f"Не найдено задание {aid}")
            if sid in seen:
                if seen[sid] != digest:
                    raise SubmissionError("conflict", "submission_id", f"Изменено содержимое сдачи {sid}")
                continue
            seen[sid] = digest
            features = features_for(code, assignments[aid].allowed_template, method)
            yield Document(sid, student, aid, features)
        except SubmissionError as exc:
            errors.append({"line_no": record.line_no, **exc.to_dict()})


def search(path: Path, assignment_path: Path, query_id: str, k: int,
           method: str = "token", corpus: bool = False) -> dict:
    if k < 1:
        raise SubmissionError("invalid_argument", "top", "Число результатов должно быть положительным")
    assignments = load_assignments(assignment_path)
    errors: list[dict] = []
    with JSONLSource(path).open() as records:
        documents = {doc.submission_id: doc for doc in iter_documents(records, assignments, method, corpus, errors)}
    if query_id not in documents:
        raise SubmissionError("unknown_query", "submission_id", f"Сдача {query_id} отсутствует среди принятых")
    query = documents[query_id]
    matches = []
    undefined = []
    versions = []
    for candidate in documents.values():
        if candidate.submission_id == query_id or candidate.assignment_id != query.assignment_id:
            continue
        if candidate.student_id == query.student_id:
            versions.append(candidate.submission_id)
            continue
        result = compare(query.features, candidate.features)
        item = {"right_id": candidate.submission_id, **asdict(result)}
        if result.score is None:
            undefined.append(item)
        else:
            matches.append(item)
    matches.sort(key=lambda item: (-item["score"], item["right_id"]))
    config = {"version": "2A.1", "method": method,
              "assignment": asdict(assignments[query.assignment_id])}
    return {"left_id": query_id, "config": config, "config_hash": stable_hash(config),
            "indexed": len(documents), "eligible": len(matches) + len(undefined),
            "top": matches[:k], "undefined": undefined, "same_student_versions": sorted(versions),
            "input_errors": errors}
