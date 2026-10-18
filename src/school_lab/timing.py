from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from time import perf_counter
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
R = TypeVar("R")


@dataclass(frozen=True, slots=True)
class Measurement:
    function: str
    duration_ms: float


def timed(sink: Callable[[Measurement], None]) -> Callable[[Callable[P, R]], Callable[P, R]]:

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @wraps(function)
        def wrapped(*args: P.args, **kwargs: P.kwargs) -> R:
            start = perf_counter()
            try:
                return function(*args, **kwargs)
            finally:
                sink(Measurement(function.__name__, (perf_counter() - start) * 1000))
        return wrapped
    return decorate
