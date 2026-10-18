import json
from collections.abc import Mapping
from datetime import datetime
from school_lab.errors import SubmissionError
from school_lab.models import AIDeclaration, Submission

SUBMISSION_FIELDS = frozenset({
    "schema_version", "submission_id", "student_id", "assignment_id", "submitted_at",
    "text", "code", "template_id", "ai_declaration",
})
DECLARATION_FIELDS = frozenset({"used", "tool", "purpose", "verified_by_student"})


def require_object(raw: object, name: str) -> dict[str, object]:
    if not isinstance(raw, dict) or any(not isinstance(k, str) for k in raw):
        raise SubmissionError("schema_error", name, "Ожидается объект со строковыми ключами")
    for key in raw:
        require_string(key, name, nonempty=False)
    return raw


def require_fields(raw: Mapping[str, object], expected: frozenset[str], prefix: str = "") -> None:
    missing = expected - raw.keys()
    extra = raw.keys() - expected
    if missing:
        raise SubmissionError("schema_error", prefix + sorted(missing)[0], "Обязательное поле отсутствует")
    if extra:
        raise SubmissionError("schema_error", prefix + sorted(extra)[0], "Неизвестное поле")


def require_string(value: object, name: str, *, nonempty: bool = True) -> str:
    if not isinstance(value, str):
        raise SubmissionError("schema_error", name, "Ожидается строка")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise SubmissionError("schema_error", name, "Строка содержит недопустимую последовательность Unicode") from exc
    if nonempty and not value.strip():
        raise SubmissionError("schema_error", name, "Строка должна быть непустой")
    return value


def optional_string(value: object, name: str) -> str | None:
    return None if value is None else require_string(value, name)


def require_bool(value: object, name: str) -> bool:
    if type(value) is not bool:
        raise SubmissionError("schema_error", name, "Ожидается bool без преобразования типов")
    return value


def validate_timestamp(value: object, name: str = "submitted_at") -> str:
    text = require_string(value, name)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise SubmissionError("schema_error", name, "Ожидается ISO 8601 с часовым поясом") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise SubmissionError("schema_error", name, "Часовой пояс обязателен")
    return text


def parse_submission(raw: object) -> Submission:
    data = require_object(raw, "submission")
    require_fields(data, SUBMISSION_FIELDS)
    version = data["schema_version"]
    if type(version) is not int:
        raise SubmissionError("schema_error", "schema_version", "Ожидается int; bool не допускается")
    if version != 1:
        raise SubmissionError("unsupported_version", "schema_version", "Поддерживается версия 1")
    ai = require_object(data["ai_declaration"], "ai_declaration")
    require_fields(ai, DECLARATION_FIELDS, "ai_declaration.")
    declaration = AIDeclaration(
        require_bool(ai["used"], "ai_declaration.used"),
        optional_string(ai["tool"], "ai_declaration.tool"),
        optional_string(ai["purpose"], "ai_declaration.purpose"),
        require_bool(ai["verified_by_student"], "ai_declaration.verified_by_student"),
    )
    if declaration.used and (declaration.tool is None or declaration.purpose is None):
        raise SubmissionError("schema_error", "ai_declaration", "При used=true нужны tool и purpose")
    text = require_string(data["text"], "text", nonempty=False)
    code = require_string(data["code"], "code", nonempty=False)
    if not text.strip() and not code.strip():
        raise SubmissionError("schema_error", "text/code", "Текст или код должны быть непустыми")
    return Submission(
        version, require_string(data["submission_id"], "submission_id"),
        require_string(data["student_id"], "student_id"),
        require_string(data["assignment_id"], "assignment_id"),
        validate_timestamp(data["submitted_at"]), text, code,
        optional_string(data["template_id"], "template_id"), declaration,
    )


def reject_repeated_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        require_string(key, "json", nonempty=False)
        if key in result:
            raise SubmissionError("invalid_json", key, "Повтор ключа JSON")
        result[key] = value
    return result


def reject_constant(value: str) -> object:
    raise SubmissionError("invalid_json", "json", f"Недопустимая константа: {value}")


def decode_json(text: str) -> object:
    try:
        return json.loads(text, object_pairs_hook=reject_repeated_keys, parse_constant=reject_constant)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise SubmissionError("invalid_json", "json", "Повреждённый JSON или слишком большая вложенность") from exc
    except ValueError as exc:
        raise SubmissionError("invalid_json", "json", "Значение JSON превышает ограничения разбора") from exc
