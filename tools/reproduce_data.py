import ast
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def assigned(cell: str, name: str) -> ast.expr:
    for node in ast.parse(cell).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    raise ValueError(f"Не найдено присваивание {name}")


def main() -> None:
    notebook = json.loads((ROOT / "materials/examples.ipynb").read_text(encoding="utf-8"))
    def cell(index: int) -> str: return "".join(notebook["cells"][index]["source"])
    corpus_call = assigned(cell(4), "PUBLIC_SUBMISSIONS")
    submissions = json.loads(ast.literal_eval(corpus_call.args[0]))
    invalid = []
    for case in assigned(cell(33), "validation_cases").elts:
        change = case.elts[0]
        raw = copy.deepcopy(submissions[0])
        raw.update({kw.arg: ast.literal_eval(kw.value) for kw in change.keywords})
        invalid.append(raw)
    assignment_call = assigned(cell(56), "assignment")
    name, template, requirements = (ast.literal_eval(arg) for arg in assignment_call.args)
    assignments = [{"assignment_id": name, "allowed_template": template, "requirements": list(requirements)}]
    conflict = copy.deepcopy(submissions[0]); conflict["text"] = "Другое содержимое с тем же ID"
    bad = copy.deepcopy(submissions[0]); bad.update(submission_id="bad-record", student_id="")
    lines = [json.dumps(submissions[0], ensure_ascii=False), "{broken", json.dumps(submissions[0], ensure_ascii=False),
             json.dumps(conflict, ensure_ascii=False), json.dumps(bad, ensure_ascii=False), json.dumps(submissions[1], ensure_ascii=False)]
    def jsonl(values: list[object]) -> str: return "".join(json.dumps(value, ensure_ascii=False) + "\n" for value in values)
    data = ROOT / "data"
    (data / "submissions.jsonl").write_text(jsonl(submissions), encoding="utf-8")
    (data / "invalid_submissions.jsonl").write_text(jsonl(invalid), encoding="utf-8")
    (data / "assignments.json").write_text(json.dumps(assignments, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (data / "mixed.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Подготовлены сдачи, ошибочные записи, смешанный импорт и описание задания.")


if __name__ == "__main__":
    main()
