"""Reconcile confirmed provider events with the journal and private archive."""

from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from sqlalchemy.exc import NoResultFound

from .abstract import StorageApi
from .revision_snapshot import RevisionUnavailable, SnapshotLimitExceeded, package_revision
from .submission_archive import (
    ArchiveError,
    ArchiveIntegrityError,
    ArchiveObjectMissing,
    ArchiveStore,
    archive_submission,
    read_archive,
)
from .submission_contract import (
    ArchiveObject,
    ArchiveState,
    ProviderPush,
    RegisteredPush,
    SubmissionArchive,
    SubmissionConflict,
    SubmissionScopeError,
)
from .submission_policy import submission_writes_enabled


class ReconciliationStatus(StrEnum):
    COMPLETE = "complete"
    MISSING_EVENT = "missing_event"
    MISSING_ARCHIVE = "missing_archive"
    CONFLICT = "conflict"
    ARCHIVE_UNREADABLE = "archive_unreadable"
    REVISION_UNAVAILABLE = "revision_unavailable"
    TOO_LARGE = "too_large"
    PAUSED = "paused"


@dataclass(frozen=True)
class ReconciliationResult:
    event_id: str
    status: ReconciliationStatus
    push_id: int | None = None


def _matches(candidate: ProviderPush, recorded: RegisteredPush) -> bool:
    return all(
        getattr(candidate, field) == getattr(recorded, field)
        for field in ("repository_id", "revision_sha", "before_sha", "course_name", "rms_user_id")
    )


def _repair_existing_archive(
    archive: ArchiveStore, metadata: ArchiveObject, repository: Path, revision: str
) -> ReconciliationStatus:
    snapshot = package_revision(repository, revision, max_bytes=metadata.size)
    if snapshot.sha256 != metadata.sha256 or snapshot.manifest != metadata.manifest:
        return ReconciliationStatus.CONFLICT
    archive.put(metadata.key, snapshot.content)
    read_archive(archive, metadata)
    return ReconciliationStatus.COMPLETE


_states = {
    ArchiveState.READY: ReconciliationStatus.COMPLETE,
    ArchiveState.UNAVAILABLE: ReconciliationStatus.REVISION_UNAVAILABLE,
    ArchiveState.TOO_LARGE: ReconciliationStatus.TOO_LARGE,
    ArchiveState.FAILED: ReconciliationStatus.ARCHIVE_UNREADABLE,
    ArchiveState.PENDING: ReconciliationStatus.MISSING_ARCHIVE,
}


def _recover_archive(
    storage: StorageApi,
    archive: ArchiveStore,
    metadata: SubmissionArchive,
    open_repository: Callable[[ProviderPush], AbstractContextManager[Path]],
    candidate: ProviderPush,
) -> ReconciliationStatus:
    try:
        with open_repository(candidate) as repository:
            if metadata.object is not None:
                return _repair_existing_archive(archive, metadata.object, repository, candidate.revision_sha)
            result = archive_submission(storage, archive, metadata.push_id, repository)
    except ArchiveError:
        return ReconciliationStatus.ARCHIVE_UNREADABLE
    except RevisionUnavailable:
        storage.store_submission_archive(metadata.push_id, ArchiveState.UNAVAILABLE)
        return ReconciliationStatus.REVISION_UNAVAILABLE
    except SnapshotLimitExceeded:
        return ReconciliationStatus.CONFLICT
    return _states[result.state]


def _archive_status(
    storage: StorageApi,
    archive: ArchiveStore,
    recorded: RegisteredPush,
    open_repository: Callable[[ProviderPush], AbstractContextManager[Path]],
    candidate: ProviderPush,
    *,
    apply: bool,
) -> ReconciliationStatus:
    metadata = storage.get_submission_archive(recorded.push_id)
    if metadata.object is not None:
        try:
            read_archive(archive, metadata.object)
        except (ArchiveIntegrityError, ArchiveObjectMissing):
            pass
        except ArchiveError:
            return ReconciliationStatus.ARCHIVE_UNREADABLE
        else:
            return ReconciliationStatus.COMPLETE
    if apply:
        return _recover_archive(storage, archive, metadata, open_repository, candidate)
    if metadata.state in {ArchiveState.TOO_LARGE, ArchiveState.UNAVAILABLE}:
        return _states[metadata.state]
    return ReconciliationStatus.MISSING_ARCHIVE


def reconcile_submissions(
    storage: StorageApi,
    archive: ArchiveStore,
    candidates: Iterable[ProviderPush],
    open_repository: Callable[[ProviderPush], AbstractContextManager[Path]],
    *,
    apply: bool = False,
) -> Iterator[ReconciliationResult]:
    for candidate in candidates:
        if apply and not submission_writes_enabled(candidate.course_name):
            yield ReconciliationResult(candidate.event_id, ReconciliationStatus.PAUSED)
            continue
        recorded = storage.find_registered_push(candidate.provider, candidate.event_id)
        if recorded is None and apply:
            try:
                push_id = storage.register_submission_push(candidate)
                recorded = storage.get_registered_push(push_id)
            except (NoResultFound, SubmissionConflict, SubmissionScopeError):
                yield ReconciliationResult(candidate.event_id, ReconciliationStatus.CONFLICT)
                continue
        if recorded is None:
            yield ReconciliationResult(candidate.event_id, ReconciliationStatus.MISSING_EVENT)
            continue
        if not _matches(candidate, recorded):
            yield ReconciliationResult(candidate.event_id, ReconciliationStatus.CONFLICT, recorded.push_id)
            continue
        state = _archive_status(storage, archive, recorded, open_repository, candidate, apply=apply)
        yield ReconciliationResult(candidate.event_id, state, recorded.push_id)
