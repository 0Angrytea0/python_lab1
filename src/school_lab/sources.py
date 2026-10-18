import copy
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Protocol, TextIO
from school_lab.errors import SubmissionError
from school_lab.parsing import decode_json


@dataclass(frozen=True, slots=True)
class SourceRecord:
    line_no: int
    raw: object = None
    error: SubmissionError | None = None


class SubmissionSource(Protocol):
    def open(self) -> AbstractContextManager[Iterator[SourceRecord]]: ...


def read_jsonl_records(stream: TextIO, max_line_chars: int) -> Iterator[SourceRecord]:
    number = 0
    while line := stream.readline(max_line_chars + 1):
        number += 1
        if len(line) > max_line_chars:
            while not line.endswith("\n"):
                line = stream.readline(max_line_chars + 1)
                if not line:
                    break
            yield SourceRecord(number, error=SubmissionError(
                "input_limit", "json", "Превышен предел длины строки источника"))
            continue
        try:
            raw = decode_json(line)
        except SubmissionError as exc:
            yield SourceRecord(number, error=exc)
        else:
            yield SourceRecord(number, raw)


class InMemorySource:
    def __init__(self, values: Sequence[object]) -> None:
        self._values = copy.deepcopy(tuple(values))

    @contextmanager
    def open(self) -> Iterator[Iterator[SourceRecord]]:
        yield (SourceRecord(i, copy.deepcopy(raw)) for i, raw in enumerate(self._values, 1))


class JSONLSource:
    def __init__(self, path: Path, max_line_chars: int = 1_000_000) -> None:
        if max_line_chars < 1:
            raise ValueError("max_line_chars должен быть положительным")
        self.path = path
        self.max_line_chars = max_line_chars
        self.last_closed: bool | None = None

    @contextmanager
    def open(self) -> Iterator[Iterator[SourceRecord]]:
        handle = self.path.open(encoding="utf-8-sig")
        try:
            with handle:
                yield read_jsonl_records(handle, self.max_line_chars)
        finally:
            self.last_closed = handle.closed


class StringIOSource:
    def __init__(self, stream: StringIO, max_line_chars: int = 1_000_000) -> None:
        if max_line_chars < 1:
            raise ValueError("max_line_chars должен быть положительным")
        self.stream = stream
        self.max_line_chars = max_line_chars

    @contextmanager
    def open(self) -> Iterator[Iterator[SourceRecord]]:
        position = self.stream.tell()
        self.stream.seek(0)
        records = read_jsonl_records(self.stream, self.max_line_chars)
        try:
            yield records
        finally:
            records.close()
            self.stream.seek(position)
