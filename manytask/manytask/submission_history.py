"""Authenticated per-task submission history and private archive download."""

from dataclasses import asdict
from http import HTTPStatus
from io import BytesIO

from flask import abort, request, send_file, session, url_for
from flask.typing import ResponseReturnValue

from .course import CourseStatus
from .main import CustomFlask
from .submission_archive import ArchiveError, ArchiveObjectMissing, read_archive
from .submission_contract import ArchiveState

_PAGE_SIZE = 50
_MAX_ID = 2**31 - 1
_PRIVATE_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def _authorized_student(app: CustomFlask, course_name: str) -> str:
    actor = session.get("manytask", {}).get("username")
    if not actor:
        abort(HTTPStatus.FORBIDDEN)
    course = app.storage_api.get_course(course_name)
    if course is None:
        abort(HTTPStatus.NOT_FOUND)
    target = request.args.get("username", actor)
    if app.storage_api.check_if_course_admin(course_name, actor):
        return target
    if (
        target != actor
        or course.status in {CourseStatus.CREATED, CourseStatus.HIDDEN}
        or not app.storage_api.check_user_on_course(course_name, actor)
    ):
        abort(HTTPStatus.FORBIDDEN)
    return actor


def list_attempts(app: CustomFlask, course_name: str, task_name: str) -> ResponseReturnValue:
    student = _authorized_student(app, course_name)
    before_id = request.args.get("before_id", type=int)
    if "before_id" in request.args and (before_id is None or not 1 <= before_id <= _MAX_ID):
        abort(HTTPStatus.BAD_REQUEST, "Invalid history cursor")
    history = app.storage_api.list_submission_history(
        course_name, student, task_name, before_id=before_id, limit=_PAGE_SIZE + 1
    )
    attempts = []
    for row in history[:_PAGE_SIZE]:
        attempt = asdict(row)
        for key in ("submit_time", "received_at", "completed_at"):
            timestamp = attempt[key]
            if timestamp is not None:
                attempt[key] = timestamp.isoformat()
        attempt["download_url"] = None
        if row.archive_state is ArchiveState.READY and app.submission_archive is not None:
            attempt["download_url"] = url_for(
                "api.download_submission",
                course_name=course_name,
                task_name=task_name,
                submission_id=row.submission_id,
                username=student,
            )
        attempts.append(attempt)
    cursor = history[_PAGE_SIZE - 1].submission_id if len(history) > _PAGE_SIZE else None
    return {"attempts": attempts, "next_before_id": cursor}, HTTPStatus.OK, _PRIVATE_HEADERS


def download_attempt(app: CustomFlask, course_name: str, task_name: str, submission_id: int) -> ResponseReturnValue:
    student = _authorized_student(app, course_name)
    if not 1 <= submission_id <= _MAX_ID:
        abort(HTTPStatus.NOT_FOUND)
    snapshot = app.storage_api.get_task_submission_archive(course_name, student, task_name, submission_id)
    if snapshot is None or snapshot.object is None or app.submission_archive is None:
        abort(HTTPStatus.NOT_FOUND, "A snapshot is unavailable for this attempt")
    try:
        content = read_archive(app.submission_archive, snapshot.object)
    except ArchiveObjectMissing:
        abort(HTTPStatus.NOT_FOUND, "A snapshot is unavailable for this attempt")
    except ArchiveError:
        abort(HTTPStatus.SERVICE_UNAVAILABLE, "Could not verify the submission snapshot")
    response = send_file(
        BytesIO(content),
        mimetype="application/zip",
        as_attachment=True,
        download_name=f"submission-{submission_id}.zip",
        conditional=False,
        etag=False,
    )
    response.headers.update(_PRIVATE_HEADERS)
    return response
