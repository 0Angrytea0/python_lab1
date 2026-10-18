import hashlib
import json
from dataclasses import asdict
from school_lab.models import Submission


def stable_hash(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def submission_hash(value: Submission) -> str:
    return stable_hash(asdict(value))
