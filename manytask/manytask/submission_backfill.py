"""Preview and import submission evidence from a confirmed historical CI export."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

import click
from flask import current_app
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import NoResultFound

from .abstract import StorageApi
from .main import CustomFlask
from .revision_snapshot import RevisionUnavailable, SnapshotLimitExceeded, package_revision
from .submission_archive import ArchiveStore, archive_submission
from .submission_contract import (
    ArchiveState,
    HistoricalResult,
    ProviderPush,
    RunRegistration,
    SubmissionConflict,
    SubmissionScopeError,
)
from .verdict import SubmissionVerdict


class HistoricalTaskEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task_name: str
    verdict: SubmissionVerdict
    submit_time: AwareDatetime
    reported_score: int | None = None
    applied_score: int | None = None

    def as_result(self) -> HistoricalResult:
        return HistoricalResult(self.task_name, self.verdict, self.submit_time, self.reported_score, self.applied_score)


class HistoricalCiRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["gitlab", "sourcecraft"]
    pipeline_id: str
    run_url: str | None = None
    course_name: str
    rms_user_id: str | None = None
    repository_id: str | None = None
    repository: Path | None = None
    revision_sha: str | None = None
    before_sha: str | None = None
    attempts: list[HistoricalTaskEvidence] = Field(default_factory=list)
    applied_score: int | None = None
    config_version: str = "unknown"
    checker_version: str = "unknown"


@dataclass(frozen=True)
class BackfillResult:
    pipeline_id: str
    status: str
    push_id: int | None = None
    submission_ids: tuple[int, ...] = ()


def _confirmed_identity(record: HistoricalCiRecord, mirror_root: Path) -> tuple[ProviderPush, Path] | None:
    if not record.revision_sha or not record.repository_id or not record.rms_user_id or record.repository is None:
        return None
    if record.repository.is_absolute():
        raise ValueError("Repository path must be relative to the trusted mirror root")
    repository = (mirror_root / record.repository).resolve()
    if not repository.is_relative_to(mirror_root):
        raise ValueError("Repository path is outside the trusted mirror root")
    event_id = f"historical:{record.repository_id}:{record.pipeline_id}"
    return ProviderPush(
        record.provider,
        event_id,
        record.repository_id,
        record.revision_sha,
        record.before_sha,
        record.course_name,
        record.rms_user_id,
    ), repository


def _verify_source(
    storage: StorageApi, push: ProviderPush, repository: Path, results: tuple[HistoricalResult, ...]
) -> str | None:
    user = storage.get_stored_user_by_rms_id(push.rms_user_id)
    if user is None or not storage.check_user_on_course(push.course_name, user.username):
        return "missing_enrollment"
    try:
        for result in results:
            storage.find_task(push.course_name, result.task_name, include_disabled=True)
        package_revision(repository, push.revision_sha)
    except (KeyError, NoResultFound):
        return "unknown_task"
    except RevisionUnavailable:
        return "revision_unavailable"
    except SnapshotLimitExceeded:
        return "too_large"
    return None


def backfill_submission(
    storage: StorageApi,
    archive: ArchiveStore | None,
    mirror_root: Path,
    record: HistoricalCiRecord,
    *,
    apply: bool = False,
) -> BackfillResult:
    identity = _confirmed_identity(record, mirror_root.resolve())
    if identity is None:
        evidence = "score_only" if record.applied_score is not None else "unconfirmed"
        return BackfillResult(record.pipeline_id, evidence)
    push, repository = identity
    results = tuple(attempt.as_result() for attempt in record.attempts)
    tasks = tuple(result.task_name for result in results)
    if len(set(tasks)) != len(tasks):
        raise ValueError("A historical CI run must list a task at most once")
    registration = RunRegistration(
        record.pipeline_id, tasks, record.config_version, record.checker_version, record.run_url
    )
    error = _verify_source(storage, push, repository, results)
    if error is not None:
        return BackfillResult(record.pipeline_id, error)
    if not apply:
        return BackfillResult(record.pipeline_id, "confirmed" if results else "confirmed_archive_only")
    if archive is None:
        raise ValueError("Private archive is not configured")

    push_id = storage.register_submission_push(push, historical=True)
    metadata = archive_submission(storage, archive, push_id, repository)
    if metadata.state is not ArchiveState.READY:
        return BackfillResult(record.pipeline_id, metadata.state.value, push_id)
    run_id = storage.start_submission_run(push_id, registration)
    submission_ids = tuple(storage.store_historical_submission(run_id, result) for result in results)
    return BackfillResult(
        record.pipeline_id, "imported" if results else "archived_without_result", push_id, submission_ids
    )


@click.command("backfill-submissions")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.argument("mirror_root", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--apply", is_flag=True, help="Import only records with confirmed source evidence.")
def backfill_submissions(manifest: Path, mirror_root: Path, *, apply: bool) -> None:
    app: CustomFlask = current_app  # type: ignore
    if apply and app.submission_archive is None:
        raise click.ClickException("Private archive is not configured")
    with manifest.open() as stream:
        for index, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                record = HistoricalCiRecord.model_validate_json(line)
                result = backfill_submission(app.storage_api, app.submission_archive, mirror_root, record, apply=apply)
            except (ValidationError, ValueError, NoResultFound, SubmissionConflict, SubmissionScopeError):
                click.echo(json.dumps({"line": index, "status": "invalid_or_conflicting_evidence"}))
                continue
            click.echo(json.dumps(asdict(result), sort_keys=True))
