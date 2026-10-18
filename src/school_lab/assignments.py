from pathlib import Path
from school_lab.errors import SubmissionError
from school_lab.models import Assignment
from school_lab.parsing import decode_json, require_fields, require_object, require_string


def load_assignments(path: Path) -> dict[str, Assignment]:
    raw = decode_json(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, list):
        raise SubmissionError("schema_error", "assignments", "Ожидается список заданий")
    result: dict[str, Assignment] = {}
    for item in raw:
        data = require_object(item, "assignment")
        require_fields(data, frozenset({"assignment_id", "allowed_template", "requirements"}))
        name = require_string(data["assignment_id"], "assignment_id")
        template = require_string(data["allowed_template"], "allowed_template", nonempty=False)
        requirements = data["requirements"]
        if not isinstance(requirements, list):
            raise SubmissionError("schema_error", "requirements", "Ожидается список строк")
        rules = tuple(require_string(rule, "requirements") for rule in requirements)
        if name in result:
            raise SubmissionError("conflict", "assignment_id", "Задание уже определено")
        result[name] = Assignment(name, template, rules)
    return result
