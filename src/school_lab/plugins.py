from importlib.metadata import entry_points
from school_lab.errors import AnalysisFailure
from school_lab.registry import AnalyzerRegistry


def load_plugins(registry: AnalyzerRegistry) -> tuple[str, ...]:
    names: list[str] = []
    for entry in entry_points(group="school_lab.analyzers"):
        try:
            factory = entry.load()
        except Exception as exc:
            raise AnalysisFailure(f"Не удалось загрузить расширение {entry.name}") from exc
        registry.register(entry.name, factory)
        names.append(entry.name)
    return tuple(names)
