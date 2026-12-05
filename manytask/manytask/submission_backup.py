"""Audit restored submission archives against the restored journal."""

import json
from collections.abc import Iterator
from dataclasses import asdict, dataclass

import click
from flask import current_app

from .abstract import StorageApi
from .main import CustomFlask
from .submission_archive import ArchiveError, ArchiveIntegrityError, ArchiveObjectMissing, ArchiveStore, read_archive


@dataclass(frozen=True)
class BackupEntry:
    event_id: str
    push_id: int
    state: str
    sha256: str | None
    key: str | None


def audit_submission_backup(storage: StorageApi, archive: ArchiveStore, course_name: str) -> Iterator[BackupEntry]:
    for event_id, submission in storage.iter_submission_archives(course_name):
        metadata = submission.object
        if metadata is None:
            yield BackupEntry(event_id, submission.push_id, submission.state.value, None, None)
            continue
        try:
            read_archive(archive, metadata)
        except ArchiveObjectMissing:
            state = "missing"
        except ArchiveIntegrityError:
            state = "corrupt"
        except ArchiveError:
            state = "unreadable"
        else:
            state = "verified"
        yield BackupEntry(event_id, submission.push_id, state, metadata.sha256, metadata.key)


@click.command("verify-submission-backup")
@click.argument("course_name")
def verify_submission_backup(course_name: str) -> None:
    app: CustomFlask = current_app  # type: ignore
    if app.submission_archive is None or app.storage_api.get_course(course_name) is None:
        raise click.ClickException("A course and configured submission archive are required")
    failed = False
    for entry in audit_submission_backup(app.storage_api, app.submission_archive, course_name):
        click.echo(json.dumps(asdict(entry), sort_keys=True))
        failed |= entry.state in {"missing", "corrupt", "unreadable"}
    if failed:
        raise click.ClickException("One or more stored snapshots failed verification")
