from school_lab.models import AnalysisContext, AnalysisReport, Finding, Submission
from school_lab.reports import make_report


class DeclarationAnalyzer:
    analyzer_id = "declaration"
    analyzer_version = "1.0"

    def analyze(self, submission: Submission, context: AnalysisContext) -> AnalysisReport:
        ai = submission.ai_declaration
        complete = bool(ai.tool and ai.tool.strip() and ai.purpose and ai.purpose.strip())
        if ai.used and not complete:
            text = "Заявлено применение ИИ, но инструмент или цель не заполнены. Нужна проверка."
        elif ai.used:
            text = f"Декларация заполнена: инструмент - {ai.tool}; цель - {ai.purpose}."
        else:
            text = "Использование ИИ не заявлено. Авторство автоматически не определялось."
        finding = Finding("rubric_feedback", None, (), text)
        return make_report(submission, context, self.analyzer_id, self.analyzer_version, (finding,),
                           review_required=ai.used and (not complete or not ai.verified_by_student))
