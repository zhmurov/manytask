"""Accept SourceCraft push deliveries and archive the registered revision."""

import hmac
import os
import re
from http import HTTPStatus
from typing import Any

from flask import abort, request
from sqlalchemy.exc import NoResultFound

from .abstract import RmsApiException
from .git_snapshot import provider_snapshot_repository
from .main import CustomFlask
from .revision_snapshot import RevisionUnavailable
from .sourcecraft import SourceCraftApi
from .submission_archive import archive_submission
from .submission_contract import ArchiveState, ProviderPush, SubmissionConflict, SubmissionScopeError

_EVENT = "repository.push"
_HEX_SHA = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")


def parse_sourcecraft_push(payload: object, event_id: str, course_name: str) -> ProviderPush | None:
    if not isinstance(payload, dict) or not event_id:
        raise ValueError("A SourceCraft push needs its signed event metadata")
    header: dict[str, Any] = payload["header"]
    repository: dict[str, Any] = payload["repository"]
    ref: dict[str, Any] = payload["ref_update"]
    if header["type"] != _EVENT or header["id"] != event_id or header["repository_id"] != repository["id"]:
        raise ValueError("SourceCraft headers do not match the signed push metadata")
    revision = ref["after_sha"]
    ref_name = ref["ref"]
    if not isinstance(revision, str) or not _HEX_SHA.fullmatch(revision) or not isinstance(ref_name, str):
        raise ValueError("A SourceCraft push needs a full revision SHA and a ref")
    if not ref_name.startswith("refs/heads/") or not revision.strip("0"):
        return None
    return ProviderPush(
        "sourcecraft", event_id, repository["id"], revision, ref["before_sha"], course_name, payload["pusher"]["id"]
    )


def receive_sourcecraft_push(app: CustomFlask, course_name: str) -> tuple[dict[str, str | int], HTTPStatus]:
    secret = os.environ.get("MANYTASK_SOURCECRAFT_SUBMISSION_WEBHOOK_SECRET", "")
    supplied = request.headers.get("X-Src-Signature", "")
    request.max_content_length = 8 * 1024 * 1024
    expected = hmac.new(secret.encode(), request.get_data(), "sha256").hexdigest()
    if not secret or not re.fullmatch(r"[a-f0-9]{64}", supplied) or not hmac.compare_digest(supplied, expected):
        abort(HTTPStatus.FORBIDDEN, "Invalid SourceCraft signature")
    if request.headers.get("X-Src-Event") != _EVENT:
        abort(HTTPStatus.BAD_REQUEST, "Expected a repository.push event")
    read_token = os.environ.get("MANYTASK_SOURCECRAFT_SUBMISSION_READ_TOKEN", "")
    if app.submission_archive is None or not read_token or not isinstance(app.rms_api, SourceCraftApi):
        abort(HTTPStatus.SERVICE_UNAVAILABLE, "SourceCraft submission archiving is disabled")

    try:
        push = parse_sourcecraft_push(request.get_json(), request.headers.get("X-Src-Event-ID", ""), course_name)
    except (KeyError, TypeError, ValueError):
        abort(HTTPStatus.BAD_REQUEST, "Invalid SourceCraft push metadata")
    if push is None:
        return {}, HTTPStatus.NO_CONTENT
    course = app.storage_api.get_course(course_name)
    if course is None:
        abort(HTTPStatus.NOT_FOUND, "Course not found")
    try:
        clone_url = app.rms_api.resolve_submission_repository(course, push.repository_id, push.rms_user_id)
        push_id = app.storage_api.register_submission_push(push)
    except SubmissionConflict:
        abort(HTTPStatus.CONFLICT, "The SourceCraft event ID already identifies a different push")
    except (NoResultFound, RmsApiException, SubmissionScopeError):
        abort(HTTPStatus.FORBIDDEN, "The push is outside the enrolled student's repository")

    archived = app.storage_api.get_submission_archive(push_id)
    if archived.state is not ArchiveState.READY:
        try:
            with provider_snapshot_repository(clone_url, "git", push.revision_sha, read_token) as repository:
                archived = archive_submission(app.storage_api, app.submission_archive, push_id, repository)
        except RevisionUnavailable:
            archived = app.storage_api.store_submission_archive(push_id, ArchiveState.UNAVAILABLE)
    return {"push_id": push_id, "archive_state": archived.state.value}, HTTPStatus.ACCEPTED
