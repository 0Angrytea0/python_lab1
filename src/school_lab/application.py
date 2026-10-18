from dataclasses import dataclass
from school_lab.analyzers import LengthAnalyzer, MissingExplanationAnalyzer, TemplateAnalyzer
from school_lab.registry import AnalyzerRegistry
from school_lab.repositories import InMemorySubmissionRepository
from school_lab.services import AnalysisService, SubmissionService


@dataclass(frozen=True, slots=True)
class Application:
    repository: InMemorySubmissionRepository
    registry: AnalyzerRegistry
    submissions: SubmissionService
    analysis: AnalysisService


def build_application() -> Application:
    repository = InMemorySubmissionRepository()
    registry = AnalyzerRegistry()
    registry.register("length", LengthAnalyzer)
    registry.register("template", TemplateAnalyzer)
    registry.register("missing-explanation", MissingExplanationAnalyzer)
    return Application(repository, registry, SubmissionService(repository), AnalysisService(repository, registry))
