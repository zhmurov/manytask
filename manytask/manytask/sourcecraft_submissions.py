"""Accept SourceCraft push deliveries and archive the registered revision."""

import hmac
import os
import re
from http import HTTPStatus
from typing import Any

from flask import abort, request
from flask.typing import ResponseReturnValue
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import NoResultFound

from .abstract import RmsApiException
from .git_snapshot import provider_snapshot_repository
from .main import CustomFlask
from .revision_snapshot import RevisionUnavailable
from .sourcecraft import SourceCraftApi
from .submission_archive import archive_submission
from .submission_auth import issue_submission_report_token
from .submission_contract import (
    ArchiveState,
    ProviderPush,
    RunCompletion,
    RunOutcome,
    RunRegistration,
    SubmissionConflict,
    SubmissionScopeError,
)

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


class SourceCraftRunRequest(BaseModel):
    event_id: str = Field(min_length=1, max_length=255)
    student_repository_id: str = Field(min_length=1, max_length=80)
    caller_id: str = Field(min_length=1, max_length=255)
    sha: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    before_sha: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    grading_repository_id: str = Field(min_length=1, max_length=80)
    grading_run_slug: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    dispatcher_run_slug: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    config_version: str
    checker_version: str


class SourceCraftRunCompletion(BaseModel):
    outcome: RunOutcome
    failure_stage: str | None = None


def start_sourcecraft_run(app: CustomFlask, course_name: str) -> ResponseReturnValue:
    if not isinstance(app.rms_api, SourceCraftApi) or not app.secret_key:
        abort(HTTPStatus.SERVICE_UNAVAILABLE, "SourceCraft grading is disabled")
    try:
        data = SourceCraftRunRequest.model_validate(request.get_json())
    except ValidationError:
        abort(HTTPStatus.BAD_REQUEST, "Invalid SourceCraft grading run metadata")
    push = app.storage_api.find_registered_push("sourcecraft", data.event_id)
    if push is None:
        abort(HTTPStatus.NOT_FOUND, "The SourceCraft push has not arrived")
    if (push.course_name, push.repository_id, push.rms_user_id, push.revision_sha, push.before_sha) != (
        course_name,
        data.student_repository_id,
        data.caller_id,
        data.sha,
        data.before_sha,
    ):
        abort(HTTPStatus.FORBIDDEN, "The workflow does not match the registered SourceCraft push")
    if app.storage_api.get_submission_archive(push.push_id).state is not ArchiveState.READY:
        abort(HTTPStatus.CONFLICT, "The SourceCraft source archive is not ready")
    try:
        run_url = app.rms_api.verify_grading_run(data.grading_repository_id, data.grading_run_slug)
        dispatcher = f"{data.student_repository_id}:{data.dispatcher_run_slug}"
        grading_run = f"{data.grading_repository_id}:{data.grading_run_slug}"
        provider_run_id = f"{dispatcher}/{grading_run}"
        tasks = tuple(
            task.name
            for group in app.storage_api.get_groups(course_name, enabled=True)
            for task in group.tasks
            if task.enabled
        )
        run_id = app.storage_api.start_submission_run(
            push.push_id, RunRegistration(provider_run_id, tasks, data.config_version, data.checker_version, run_url)
        )
    except RmsApiException:
        abort(HTTPStatus.FORBIDDEN, "The private SourceCraft grading run could not be verified")
    except SubmissionConflict:
        abort(HTTPStatus.CONFLICT, "The SourceCraft run already has different metadata")
    except (ValueError, NoResultFound):
        abort(HTTPStatus.BAD_REQUEST, "The SourceCraft grading run could not be registered")

    return (
        {
            "run_id": run_id,
            "task_credentials": {
                task: issue_submission_report_token(app.secret_key, course_name, run_id, task) for task in tasks
            },
        },
        HTTPStatus.OK,
        {"Cache-Control": "no-store"},
    )


def finish_sourcecraft_run(app: CustomFlask, course_name: str, run_id: int) -> ResponseReturnValue:
    if not isinstance(app.rms_api, SourceCraftApi):
        abort(HTTPStatus.SERVICE_UNAVAILABLE, "SourceCraft grading is disabled")
    try:
        data = SourceCraftRunCompletion.model_validate(request.get_json())
        completion = RunCompletion(data.outcome, data.failure_stage)
        finished = app.storage_api.finish_submission_run(course_name, run_id, completion, provider="sourcecraft")
    except ValueError as exc:
        if isinstance(exc, SubmissionConflict):
            abort(HTTPStatus.CONFLICT, "The SourceCraft run already has a different completion")
        abort(HTTPStatus.BAD_REQUEST, "Invalid SourceCraft run outcome")
    except NoResultFound:
        abort(HTTPStatus.NOT_FOUND, "Registered SourceCraft run not found")
    return {"run_id": run_id, "outcome": data.outcome.value, "completed_at": finished.isoformat()}
