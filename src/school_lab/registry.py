from collections.abc import Callable
from school_lab.contracts import Analyzer
from school_lab.errors import AnalysisFailure


class AnalyzerRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, Callable[[], Analyzer]] = {}

    def register(self, name: str, factory: Callable[[], Analyzer]) -> None:
        if not isinstance(name, str) or not name.strip() or name in self._factories:
            raise AnalysisFailure("Требуется уникальное непустое имя анализатора")
        if not callable(factory):
            raise AnalysisFailure("Фабрика должна быть вызываемым объектом")
        self._factories[name] = factory

    def create(self, name: str) -> Analyzer:
        if name not in self._factories:
            raise AnalysisFailure(f"Неизвестный анализатор: {name}")
        try:
            analyzer = self._factories[name]()
            if analyzer.analyzer_id != name or not isinstance(analyzer.analyzer_version, str) or not analyzer.analyzer_version.strip():
                raise AnalysisFailure("Имя или версия анализатора не соответствует регистрации")
            if not callable(analyzer.analyze):
                raise AnalysisFailure("У анализатора нет метода analyze")
        except AnalysisFailure:
            raise
        except Exception as exc:
            raise AnalysisFailure(f"Ошибка фабрики анализатора {name}: {type(exc).__name__}") from exc
        return analyzer
