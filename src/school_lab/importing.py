from dataclasses import asdict, dataclass, field
from school_lab.errors import SubmissionError
from school_lab.services import SubmissionService
from school_lab.sources import SubmissionSource


@dataclass
class ImportSummary:
    accepted: list[str] = field(default_factory=list)
    duplicate: list[str] = field(default_factory=list)
    errors: list[dict[str, object]] = field(default_factory=list)

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def import_source(source: SubmissionSource, service: SubmissionService) -> ImportSummary:
    summary = ImportSummary()
    with source.open() as records:
        for record in records:
            try:
                if record.error is not None:
                    raise record.error
                result = service.accept(record.raw)
            except SubmissionError as exc:
                summary.errors.append({"line_no": record.line_no, **exc.to_dict()})
            else:
                target = summary.accepted if result.status == "accepted" else summary.duplicate
                target.append(result.submission_id)
    return summary
