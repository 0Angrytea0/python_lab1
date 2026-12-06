from dataclasses import dataclass
from school_lab.analyzers import LengthAnalyzer, MissingExplanationAnalyzer, TemplateAnalyzer
from school_lab.registry import AnalyzerRegistry
from school_lab.repositories import InMemorySubmissionRepository, SubmissionRepository
from school_lab.services import AnalysisService, SubmissionService


@dataclass(frozen=True, slots=True)
class Application:
    repository: SubmissionRepository
    registry: AnalyzerRegistry
    submissions: SubmissionService
    analysis: AnalysisService


def build_application(repository: SubmissionRepository | None = None) -> Application:
    if repository is None:
        repository = InMemorySubmissionRepository()
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    registry.register("template", TemplateAnalyzer)
    registry.register("missing-explanation", MissingExplanationAnalyzer)
    return Application(repository, registry, SubmissionService(repository), AnalysisService(repository, registry))
