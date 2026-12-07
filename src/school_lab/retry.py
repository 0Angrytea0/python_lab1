import asyncio
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from school_lab.errors import TransientAnalysisFailure


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3

    def __post_init__(self) -> None:
        if type(self.max_attempts) is not int or self.max_attempts < 1:
            raise ValueError("Число попыток должно быть положительным целым")

    async def run[T](self, operation: Callable[[], Awaitable[T]], *,
                     sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                     uniform: Callable[[float, float], float] = random.uniform) -> T:
        delay_limit = 0.1
        for _ in range(1, self.max_attempts):
            try:
                return await operation()
            except TransientAnalysisFailure:
                await sleep(uniform(0.0, delay_limit))
                delay_limit = min(5.0, delay_limit * 2)
        return await operation()
