from school_lab.models import AnalysisContext, AnalysisReport, Evidence, Finding, Submission
from school_lab.reports import make_report


def nonempty_line_numbers(text: str) -> tuple[int, ...]:
    return tuple(i for i, line in enumerate(text.splitlines(), 1) if line.strip())


def template_ranges(source_code: str, template: str) -> tuple[tuple[int, int], ...]:
    if not template.strip():
        return ()
    lines = source_code.splitlines()
    pattern = template.splitlines()
    width = len(pattern)
    return tuple((i + 1, i + width) for i in range(len(lines) - width + 1)
                 if lines[i:i + width] == pattern)


class LengthAnalyzer:
    analyzer_id = "length"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        text_lines = nonempty_line_numbers(submission.text)
        code_lines = nonempty_line_numbers(submission.code)
        evidence = tuple(
            Evidence(submission.submission_id, field, i, i)
            for field, numbers in (("text", text_lines), ("code", code_lines)) for i in numbers
        )
        finding = Finding("rubric_feedback", None, evidence,
                          f"Непустые строки: text={len(text_lines)}, code={len(code_lines)}. "
                          "Длина не оценивает корректность решения.")
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, (finding,))


class TemplateAnalyzer:
    analyzer_id = "template"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        ranges = template_ranges(submission.code, context.assignment.allowed_template)
        evidence = tuple(Evidence(submission.submission_id, "code", start, end) for start, end in ranges)
        explanation = (
            f"Найдено разрешённых блоков шаблона: {len(ranges)}. Совпадение разрешено и не доказывает плагиат."
            if ranges else "Точное совпадение с разрешённым шаблоном не найдено. Нечёткое сходство не проверялось."
        )
        finding = Finding("similarity", None, evidence, explanation)
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, (finding,))


class MissingExplanationAnalyzer:
    analyzer_id = "missing-explanation"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        missing = bool(submission.code.strip()) and not submission.text.strip()
        evidence = tuple(Evidence(submission.submission_id, "code", line, line)
                         for line in nonempty_line_numbers(submission.code)) if missing else ()
        if missing:
            explanation = "Код есть, пояснение в text отсутствует. Нужна проверка."
        elif submission.code.strip():
            explanation = "Пояснение к коду заполнено. Корректность пояснения не оценивалась."
        else:
            explanation = "Код отсутствует; проверка пояснения к коду не требуется."
        finding = Finding("rubric_feedback", None, evidence, explanation)
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, (finding,),
                           review_required=missing)
