import asyncio
import unittest
from unittest.mock import AsyncMock, Mock

from school_lab.analyzers import LengthAnalyzer
from school_lab.errors import AnalysisFailure, SubmissionError, TransientAnalysisFailure
from school_lab.job_runner import ProcessAnalyzer
from school_lab.jobs import JobExecutor
from school_lab.registry import AnalyzerRegistry
from school_lab.retry import RetryPolicy
from test_lab3_executor import CONTEXT, VALUE


class UnavailableLength(LengthAnalyzer):
    def analyze(self, submission, context):
        raise TransientAnalysisFailure("Источник временно недоступен")


class RetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_recovers_with_controlled_jitter(self) -> None:
        operation = AsyncMock(side_effect=[TransientAnalysisFailure(), TransientAnalysisFailure(), 42])
        sleep = AsyncMock()
        uniform = Mock(side_effect=lambda low, high: high / 2)
        value = await RetryPolicy(3).run(operation, sleep=sleep, uniform=uniform)
        self.assertEqual(value, 42)
        self.assertEqual(operation.await_count, 3)
        self.assertEqual([call.args for call in uniform.call_args_list], [(0, 0.1), (0, 0.2)])
        self.assertEqual([call.args for call in sleep.await_args_list], [(0.05,), (0.1,)])

    async def test_exhaustion_and_delay_cap(self) -> None:
        for limit in (1, 3, 10):
            op = AsyncMock(side_effect=TransientAnalysisFailure("Недоступно"))
            sleep = AsyncMock()
            with self.assertRaises(TransientAnalysisFailure):
                await RetryPolicy(limit).run(op, sleep=sleep, uniform=lambda low, high: high)
            self.assertEqual(op.await_count, limit)
            self.assertEqual([c.args[0] for c in sleep.await_args_list],
                             [min(5.0, 0.1 * 2 ** i) for i in range(limit - 1)])

    async def test_permanent_and_unknown_outcomes(self) -> None:
        for error in (SubmissionError("schema_error", "code", "Неверная схема"), SyntaxError(),
                      AnalysisFailure(), TimeoutError(), asyncio.CancelledError()):
            with self.subTest(error=type(error).__name__):
                op, sleep = AsyncMock(side_effect=error), AsyncMock()
                with self.assertRaises(type(error)):
                    await RetryPolicy().run(op, sleep=sleep)
                op.assert_awaited_once()
                sleep.assert_not_awaited()

    async def test_cancel_during_backoff(self) -> None:
        waiting = asyncio.Event()
        async def delay(seconds: float) -> None:
            waiting.set()
            await asyncio.Event().wait()

        op = AsyncMock(side_effect=TransientAnalysisFailure())
        task = asyncio.create_task(RetryPolicy().run(op, sleep=delay))
        await asyncio.wait_for(waiting.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        op.assert_awaited_once()

    async def test_process_plugin_recovers_in_same_job(self) -> None:
        factory = Mock(side_effect=[UnavailableLength(), LengthAnalyzer()])
        registry = AnalyzerRegistry()
        registry.register("length", factory)
        async with JobExecutor(ProcessAnalyzer(registry), 1, 0, 10) as executor:
            job = executor.submit(VALUE, "length", CONTEXT, "retry-test")
            await executor.wait()
            self.assertEqual(factory.call_count, 2)
            self.assertEqual(executor.get(job.job_id).status, "succeeded")
            report = executor.report(job.job_id)
            self.assertEqual(report.submission_hash, job.submission_hash)
            repeated = executor.submit(VALUE, "length", CONTEXT, "retry-test")
            self.assertEqual(repeated.job_id, job.job_id)
            self.assertEqual(executor.report(repeated.job_id).report_id, report.report_id)
            self.assertEqual(factory.call_count, 2)

    def test_invalid_limit(self) -> None:
        for limit in (True, 0, -1, 2.5):
            with self.assertRaises(ValueError):
                RetryPolicy(limit)
