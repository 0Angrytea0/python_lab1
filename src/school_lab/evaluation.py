from collections import Counter
from collections.abc import Sequence
from math import nextafter


def check_split(documents: dict[str, dict], pairs: Sequence[dict]) -> dict[str, str]:
    families: dict[str, str] = {}
    seen = set()
    for pair in pairs:
        split = pair["split"]
        if split not in {"train", "validation", "test"}:
            raise ValueError(f"Неизвестная часть корпуса: {split}")
        left, right = (documents[pair[key]] for key in ("left_id", "right_id"))
        ids = frozenset((left["submission_id"], right["submission_id"]))
        if len(ids) != 2 or ids in seen:
            raise ValueError("Повтор пары или сравнение с собой")
        seen.add(ids)
        if left["student_id"] == right["student_id"] or left["assignment_id"] != right["assignment_id"]:
            raise ValueError("Пара не соответствует условиям сравнения")
        for key in ("derivation_relation", "template_only"):
            if type(pair[key]) is not bool:
                raise ValueError(f"Неверная метка {key}")
        for doc in (left, right):
            family = doc["family_id"]
            if families.setdefault(family, split) != split:
                raise ValueError(f"Семейство {family} попало в несколько частей")
    return families


def ratio(a: int, b: int) -> float | None:
    return a / b if b else None


def metrics(rows: Sequence[dict], threshold: float) -> dict:
    counts = Counter({"tp": 0, "fp": 0, "fn": 0, "tn": 0})
    missing = missing_positive = 0
    for row in rows:
        positive = row["derivation_relation"]
        if row["score"] is None:
            missing += 1
            missing_positive += int(positive)
        else:
            predicted = row["score"] >= threshold
            key = ("tp" if positive else "fp") if predicted else ("fn" if positive else "tn")
            counts[key] += 1
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return {**counts, "pairs": len(rows), "undefined": missing, "undefined_positive": missing_positive,
            "undefined_rate": ratio(missing, len(rows)), "precision": ratio(tp, tp + fp),
            "recall": ratio(tp, tp + fn), "f1": ratio(2 * tp, 2 * tp + fp + fn),
            "operational_recall": ratio(tp, tp + fn + missing_positive)}


def select_threshold(validation: Sequence[dict]) -> float:
    if any(row["split"] != "validation" for row in validation):
        raise ValueError("Порог подбирается только на validation")
    candidates = {row["score"] for row in validation if row["score"] is not None}
    if not candidates or not any(row["derivation_relation"] and row["score"] is not None for row in validation):
        raise ValueError("Для настройки нужна положительная пара с оценкой")
    candidates.add(nextafter(1.0, float("inf")))
    return max(candidates, key=lambda threshold: (metrics(validation, threshold)["f1"], threshold))
