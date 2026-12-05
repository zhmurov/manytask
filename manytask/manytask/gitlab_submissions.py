"""Receive a trusted GitLab push and archive its exact student revision."""

import json
import os
import re
import secrets
from collections.abc import Iterator
from contextlib import AbstractContextManager
from dataclasses import asdict
from http import HTTPStatus
from pathlib import Path
from urllib.parse import quote

import click
from flask import abort, current_app, request
from flask.typing import ResponseReturnValue
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import NoResultFound

from .abstract import RmsApiException
from .git_snapshot import provider_snapshot_repository
from .glab import GitLabApi
from .main import CustomFlask
from .revision_snapshot import RevisionUnavailable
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
from .submission_reconciliation import reconcile_submissions

_PROJECT_ID = re.compile(r"[1-9][0-9]{0,18}")
_SHA = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")


class GitLabRunRequest(BaseModel):
    push_id: int = Field(gt=0, lt=2**31)
    pipeline_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    run_id: str = Field(min_length=1, max_length=255)
    tasks: list[str] = Field(max_length=1000)
    config_version: str
    checker_version: str


class GitLabRunCompletion(BaseModel):
    outcome: RunOutcome
    failure_stage: str | None = None


def gitlab_snapshot_repository(
    base_url: str, project_path: str, revision: str, read_token: str, *, verify_ssl: bool = True
) -> AbstractContextManager[Path]:
    url = f"{base_url.rstrip('/')}/{quote(project_path, safe='/')}.git"
    return provider_snapshot_repository(url, "oauth2", revision, read_token, verify_ssl=verify_ssl)


def _webhook_token(app: CustomFlask) -> str:
    token = os.environ.get("MANYTASK_GITLAB_SUBMISSION_WEBHOOK_TOKEN", "")
    supplied_token = request.headers.get("X-Gitlab-Token", "")
    if not token or not supplied_token or not secrets.compare_digest(token.encode(), supplied_token.encode()):
        abort(HTTPStatus.FORBIDDEN, "Invalid GitLab webhook secret")
    read_token = os.environ.get("MANYTASK_GITLAB_SUBMISSION_READ_TOKEN", "")
    if app.submission_archive is None or not read_token or not isinstance(app.rms_api, GitLabApi):
        abort(HTTPStatus.SERVICE_UNAVAILABLE, "GitLab submission archiving is disabled")
    return read_token


def receive_gitlab_push(app: CustomFlask, course_name: str) -> tuple[dict[str, str | int], HTTPStatus]:
    read_token = _webhook_token(app)
    if request.headers.get("X-Gitlab-Event") != "Push Hook":
        abort(HTTPStatus.BAD_REQUEST, "Expected a GitLab Push Hook")
    payload = request.get_json()
    if not isinstance(payload, dict) or payload.get("object_kind") != "push":
        abort(HTTPStatus.BAD_REQUEST, "Malformed GitLab push")
    revision = payload.get("after")
    if isinstance(revision, str) and _SHA.fullmatch(revision) and not revision.strip("0"):
        return {}, HTTPStatus.NO_CONTENT

    project_id = str(payload.get("project_id", ""))
    event_id = request.headers.get("Idempotency-Key") or request.headers.get("X-Gitlab-Event-UUID")
    if (
        not _PROJECT_ID.fullmatch(project_id)
        or not event_id
        or not isinstance(revision, str)
        or not _SHA.fullmatch(revision)
    ):
        abort(HTTPStatus.BAD_REQUEST, "A push needs a project ID, an event ID and a full revision SHA")

    course = app.storage_api.get_course(course_name)
    if course is None:
        abort(HTTPStatus.NOT_FOUND, "Course not found")
    assert isinstance(app.rms_api, GitLabApi)
    try:
        project_path, rms_user = app.rms_api.resolve_submission_project(course, project_id)
        push = ProviderPush("gitlab", event_id, project_id, revision, payload.get("before"), course_name, rms_user.id)
        push_id = app.storage_api.register_submission_push(push)
    except SubmissionConflict:
        abort(HTTPStatus.CONFLICT, "The GitLab event ID is already in use for another push")
    except (NoResultFound, RmsApiException, SubmissionScopeError):
        abort(HTTPStatus.FORBIDDEN, "The project is outside the course's enrolled student repositories")
    except (TypeError, ValueError):
        abort(HTTPStatus.BAD_REQUEST, "Invalid GitLab push metadata")

    assert app.submission_archive is not None
    archived = app.storage_api.get_submission_archive(push_id)
    if archived.state is not ArchiveState.READY:
        try:
            with gitlab_snapshot_repository(
                app.rms_api.base_url, project_path, revision, read_token, verify_ssl=app.rms_api.verify_ssl
            ) as repository:
                archived = archive_submission(app.storage_api, app.submission_archive, push_id, repository)
        except RevisionUnavailable:
            archived = app.storage_api.store_submission_archive(push_id, ArchiveState.UNAVAILABLE)

    return {"push_id": push_id, "archive_state": archived.state.value}, HTTPStatus.ACCEPTED


def _trusted_reporter(app: CustomFlask) -> GitLabApi:
    token = os.environ.get("MANYTASK_GITLAB_SUBMISSION_REPORTER_TOKEN", "")
    scheme, _, supplied = request.headers.get("Authorization", "").partition(" ")
    if not token or scheme.lower() != "bearer" or not secrets.compare_digest(token.encode(), supplied.encode()):
        abort(HTTPStatus.FORBIDDEN, "Invalid GitLab reporter credential")
    if not isinstance(app.rms_api, GitLabApi):
        abort(HTTPStatus.SERVICE_UNAVAILABLE, "GitLab reporting is disabled")
    return app.rms_api


def start_gitlab_run(app: CustomFlask, course_name: str) -> ResponseReturnValue:
    rms_api = _trusted_reporter(app)
    try:
        data = GitLabRunRequest.model_validate(request.get_json())
    except ValidationError:
        abort(HTTPStatus.BAD_REQUEST, "Invalid GitLab run registration")
    try:
        push = app.storage_api.get_registered_push(data.push_id)
    except NoResultFound:
        abort(HTTPStatus.NOT_FOUND, "Registered push not found")
    if push.course_name != course_name or push.provider != "gitlab":
        abort(HTTPStatus.NOT_FOUND, "Registered push not found")
    archive_state = app.storage_api.get_submission_archive(push.push_id).state
    if archive_state is not ArchiveState.READY:
        return {"error": "archive_not_ready", "archive_state": archive_state.value}, HTTPStatus.CONFLICT
    try:
        run_url = rms_api.verify_submission_pipeline(push.repository_id, data.pipeline_id, push.revision_sha)
        registration = RunRegistration(
            data.run_id, tuple(data.tasks), data.config_version, data.checker_version, run_url
        )
        run_id = app.storage_api.start_submission_run(push.push_id, registration)
    except RmsApiException:
        abort(HTTPStatus.FORBIDDEN, "GitLab pipeline does not match the push")
    except SubmissionConflict:
        abort(HTTPStatus.CONFLICT, "GitLab run metadata conflicts with the journal")
    except ValueError:
        abort(HTTPStatus.BAD_REQUEST, "Invalid pipeline metadata")

    if not app.secret_key:
        abort(HTTPStatus.SERVICE_UNAVAILABLE, "Scoped report credentials are disabled")
    credentials = {
        task: issue_submission_report_token(app.secret_key, course_name, run_id, task) for task in registration.tasks
    }
    response = {
        "run_id": run_id,
        "task_credentials": credentials,
        "revision_sha": push.revision_sha,
        "repository_id": push.repository_id,
    }
    return response, HTTPStatus.OK, {"Cache-Control": "no-store"}


def finish_gitlab_run(app: CustomFlask, course_name: str, run_id: int) -> ResponseReturnValue:
    _trusted_reporter(app)
    try:
        data = GitLabRunCompletion.model_validate(request.get_json())
        completion = RunCompletion(data.outcome, data.failure_stage)
    except ValueError:
        abort(HTTPStatus.BAD_REQUEST, "Invalid GitLab run completion")
    try:
        completed_at = app.storage_api.finish_submission_run(course_name, run_id, completion, provider="gitlab")
    except NoResultFound:
        abort(HTTPStatus.NOT_FOUND, "Registered run not found")
    except SubmissionConflict:
        abort(HTTPStatus.CONFLICT, "This run already has a different completion")
    return {"run_id": run_id, "outcome": data.outcome.value, "completed_at": completed_at.isoformat()}


def _read_gitlab_deliveries(
    app: CustomFlask, course_name: str, project_id: int, hook_id: int
) -> Iterator[ProviderPush]:
    assert isinstance(app.rms_api, GitLabApi)
    course = app.storage_api.get_course(course_name)
    if course is None:
        raise click.ClickException("Course not found")
    _, user = app.rms_api.resolve_submission_project(course, str(project_id))
    for delivery in app.rms_api.submission_hook_deliveries(project_id, hook_id):
        payload = delivery.get("request_data")
        headers = delivery.get("request_headers")
        if not isinstance(payload, dict) or not isinstance(headers, list):
            continue
        if payload.get("object_kind") != "push" or str(payload.get("project_id")) != str(project_id):
            continue
        event_headers = {
            str(header.get("key", "")).lower(): header.get("value") for header in headers if isinstance(header, dict)
        }
        event_id = event_headers.get("idempotency-key") or event_headers.get("x-gitlab-event-uuid")
        revision = payload.get("after")
        if not isinstance(event_id, str) or not isinstance(revision, str) or not revision.strip("0"):
            continue
        yield ProviderPush("gitlab", event_id, str(project_id), revision, payload.get("before"), course_name, user.id)


@click.command("reconcile-gitlab-submissions")
@click.argument("course_name")
@click.argument("project_id", type=click.IntRange(min=1))
@click.argument("hook_id", type=click.IntRange(min=1))
@click.option("--apply", is_flag=True, help="Register and recover confirmed missing events and archive objects.")
def reconcile_gitlab_submissions(course_name: str, project_id: int, hook_id: int, *, apply: bool) -> None:
    app: CustomFlask = current_app  # type: ignore
    rms = app.rms_api
    if not isinstance(rms, GitLabApi) or app.submission_archive is None:
        raise click.ClickException("GitLab submission archiving is disabled")
    read_token = os.environ.get("MANYTASK_GITLAB_SUBMISSION_READ_TOKEN", "")
    if apply and not read_token:
        raise click.ClickException("GitLab repository read credential is required for recovery")

    def open_repository(push: ProviderPush) -> AbstractContextManager[Path]:
        course = app.storage_api.get_course(push.course_name)
        if course is None:
            raise RevisionUnavailable("The course is unavailable")
        path, user = rms.resolve_submission_project(course, push.repository_id)
        if user.id != push.rms_user_id:
            raise RevisionUnavailable("The student repository assignment has changed")
        return gitlab_snapshot_repository(rms.base_url, path, push.revision_sha, read_token, verify_ssl=rms.verify_ssl)

    candidates = _read_gitlab_deliveries(app, course_name, project_id, hook_id)
    for result in reconcile_submissions(
        app.storage_api, app.submission_archive, candidates, open_repository, apply=apply
    ):
        click.echo(json.dumps(asdict(result), sort_keys=True))
