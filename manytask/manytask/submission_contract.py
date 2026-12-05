"""Version 1 of the provider-independent submission journal."""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from urllib.parse import urlsplit

from .verdict import SubmissionVerdict

_MAX_COMPONENT_LENGTH = 255
_MAX_URL_LENGTH = 2048


def _validate_metadata(*values: str) -> None:
    if any(not isinstance(value, str) or not value.strip() or len(value) > _MAX_COMPONENT_LENGTH for value in values):
        raise ValueError("Invalid submission metadata")


class SubmissionConflict(ValueError):
    """A provider reused a key with different immutable metadata."""


class SubmissionScopeError(ValueError):
    """The reported task or student is outside the registered run."""


@dataclass(frozen=True)
class ProviderPush:
    """A push whose repository and enrollment were verified by the provider adapter."""

    provider: str
    event_id: str
    repository_id: str
    revision_sha: str
    before_sha: str | None
    course_name: str
    rms_user_id: str

    def __post_init__(self) -> None:
        _validate_metadata(self.provider, self.event_id, self.repository_id, self.course_name, self.rms_user_id)
        for revision in (self.revision_sha, self.before_sha):
            if revision is not None and not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
                raise ValueError("A full Git object ID is required")
        if not self.revision_sha or not self.revision_sha.strip("0"):
            raise ValueError("A push must identify an existing revision")


@dataclass(frozen=True)
class RunRegistration:
    provider_run_id: str
    tasks: tuple[str, ...]
    config_version: str
    checker_version: str
    run_url: str | None = None

    def __post_init__(self) -> None:
        _validate_metadata(self.provider_run_id, self.config_version, self.checker_version, *self.tasks)
        if self.run_url is not None:
            url = urlsplit(self.run_url)
            if (
                len(self.run_url) > _MAX_URL_LENGTH
                or any(char <= " " for char in self.run_url)
                or url.scheme not in {"https", "http"}
                or not url.hostname
                or url.username
                or url.password
                or url.query
                or url.fragment
            ):
                raise ValueError("Provide a pipeline URL without credentials or URL parameters")
        object.__setattr__(self, "tasks", tuple(sorted(set(self.tasks))))


@dataclass(frozen=True)
class SubmissionReceipt:
    score: int
    submit_time: datetime
    verdict: SubmissionVerdict
    inserted: bool = True


class ArchiveState(StrEnum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"
    TOO_LARGE = "too_large"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class ArchiveObject:
    key: str
    sha256: str
    size: int
    manifest: bytes


@dataclass(frozen=True)
class SubmissionArchive:
    push_id: int
    revision_sha: str
    state: ArchiveState
    object: ArchiveObject | None = None


@dataclass(frozen=True)
class ScopedSubmissionReport:
    run_id: int
    rms_user_id: str
    submit_time: datetime


class RunOutcome(StrEnum):
    SUCCESS = "success"
    BUILD_ERROR = "build_error"
    INCORRECT = "incorrect"
    TIMEOUT = "timeout"
    CANCELED = "canceled"
    INFRASTRUCTURE_ERROR = "infrastructure_error"


@dataclass(frozen=True)
class RunCompletion:
    outcome: RunOutcome
    failure_stage: str | None = None

    def __post_init__(self) -> None:
        if self.failure_stage is not None:
            _validate_metadata(self.failure_stage)
        if self.outcome is RunOutcome.SUCCESS and self.failure_stage is not None:
            raise ValueError("A successful run has no failed stage")


@dataclass(frozen=True)
class RegisteredPush:
    push_id: int
    provider: str
    event_id: str
    repository_id: str
    revision_sha: str
    before_sha: str | None
    course_name: str
    rms_user_id: str


@dataclass(frozen=True)
class SubmissionHistoryRow:
    submission_id: int
    verdict: SubmissionVerdict
    submit_time: datetime
    received_at: datetime
    reported_score: int | None
    applied_score: int | None
    revision_sha: str | None
    run_url: str | None
    archive_state: ArchiveState | None
    failure_stage: str | None = None
    outcome: str | None = None
    completed_at: datetime | None = None
