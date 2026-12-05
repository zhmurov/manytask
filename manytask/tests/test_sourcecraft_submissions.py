import hmac
import json
from http import HTTPStatus

import pytest
from flask import Flask

from manytask.sourcecraft_submissions import parse_sourcecraft_push, receive_sourcecraft_push

SHA = "1" * 40
PRIOR = "0" * 40
SECRET = "synthetic-webhook-secret"


def _push(revision: str = SHA) -> dict:
    return {
        "header": {"type": "repository.push", "id": "test-event", "repository_id": "test-repo"},
        "repository": {"id": "test-repo"},
        "ref_update": {"ref": "refs/heads/solution", "after_sha": revision, "before_sha": PRIOR},
        "pusher": {"id": "test-student"},
    }


def test_use_signed_repository_event_identity_and_sha() -> None:
    event = parse_sourcecraft_push(_push(), "test-event", "course")
    assert event is not None
    assert (event.provider, event.repository_id, event.rms_user_id, event.revision_sha) == (
        "sourcecraft",
        "test-repo",
        "test-student",
        SHA,
    )
    assert parse_sourcecraft_push(_push(PRIOR), "test-event", "course") is None
    with pytest.raises(ValueError, match="signed push"):
        parse_sourcecraft_push(_push(), "another-event", "course")


def test_reject_modified_body_before_api_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    app = Flask(__name__)
    app.add_url_rule("/push", view_func=lambda: receive_sourcecraft_push(app, "course"), methods=["POST"])
    monkeypatch.setenv("MANYTASK_SOURCECRAFT_SUBMISSION_WEBHOOK_SECRET", SECRET)
    body = json.dumps(_push()).encode()
    signature = hmac.new(SECRET.encode(), body, "sha256").hexdigest()
    response = app.test_client().post(
        "/push", data=body + b"\n", headers={"X-Src-Signature": signature, "X-Src-Event": "repository.push"}
    )
    assert response.status_code == HTTPStatus.FORBIDDEN


def test_reject_signed_push_from_revoked_student(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from manytask.sourcecraft import SourceCraftApi

    app = Flask(__name__)
    app.submission_archive = object()
    app.storage_api = MagicMock()
    app.storage_api.get_stored_user_by_rms_id.return_value = SimpleNamespace(username="student")
    app.storage_api.student_repository_access.return_value = ("test-repo", True)
    app.rms_api = MagicMock(spec=SourceCraftApi)
    app.add_url_rule("/push", view_func=lambda: receive_sourcecraft_push(app, "course"), methods=["POST"])
    monkeypatch.setenv("MANYTASK_SOURCECRAFT_SUBMISSION_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("MANYTASK_SOURCECRAFT_SUBMISSION_READ_TOKEN", "test-read-token")
    body = json.dumps(_push()).encode()
    signature = hmac.new(SECRET.encode(), body, "sha256").hexdigest()
    response = app.test_client().post(
        "/push",
        data=body,
        content_type="application/json",
        headers={"X-Src-Signature": signature, "X-Src-Event": "repository.push", "X-Src-Event-ID": "test-event"},
    )

    assert response.status_code == HTTPStatus.FORBIDDEN
    app.storage_api.student_repository_access.assert_called_once_with("course", "student")
    app.storage_api.register_submission_push.assert_not_called()


def test_private_sourcecraft_run_requires_the_signed_pusher() -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from manytask.api import bp
    from manytask.sourcecraft import SourceCraftApi
    from manytask.submission_contract import ArchiveState, SubmissionArchive
    from tests.helpers import make_flask_app

    app = make_flask_app(bp)
    app.secret_key = "signing-key"
    app.storage_api = MagicMock()
    app.rms_api = MagicMock(spec=SourceCraftApi)
    app.storage_api.get_course.return_value = SimpleNamespace(token="course-credential")
    app.storage_api.find_registered_push.return_value = SimpleNamespace(
        course_name="course",
        push_id=4,
        repository_id="test-repo",
        rms_user_id="test-student",
        revision_sha=SHA,
        before_sha=PRIOR,
    )
    app.storage_api.get_submission_archive.return_value = SubmissionArchive(4, SHA, ArchiveState.READY)
    app.storage_api.start_submission_run.return_value = 5
    app.storage_api.get_groups.return_value = [SimpleNamespace(tasks=[SimpleNamespace(name="hello", enabled=True)])]
    app.rms_api.verify_grading_run.return_value = "https://source.example.test/school/private/cicd/runs/9"
    data = {
        "event_id": "test-event",
        "student_repository_id": "test-repo",
        "caller_id": "someone-else",
        "sha": SHA,
        "before_sha": PRIOR,
        "grading_repository_id": "private",
        "grading_run_slug": "9",
        "dispatcher_run_slug": "12",
        "config_version": "v1",
        "checker_version": "image",
    }
    path = "/api/course/submissions/sourcecraft/runs"
    with app.test_client() as client:
        response = client.post(path, json=data, headers={"Authorization": "Bearer course-credential"})
        assert response.status_code == HTTPStatus.FORBIDDEN
        app.rms_api.verify_grading_run.assert_not_called()
        response = client.post(
            path,
            json={**data, "caller_id": "test-student"},
            headers={"Authorization": "Bearer course-credential"},
        )
    assert response.status_code == HTTPStatus.OK
    assert response.headers["Cache-Control"] == "no-store"
    assert set(response.json["task_credentials"]) == {"hello"}
    assert app.storage_api.start_submission_run.call_args.args[1].provider_run_id == "test-repo:12/private:9"


def test_reconcile_accepts_only_retained_raw_signed_sourcecraft_events() -> None:
    import base64
    from io import BytesIO

    import click

    from manytask.sourcecraft_submissions import _read_retained_sourcecraft_deliveries

    body = json.dumps(_push(), indent=2).encode()
    envelope = {
        "event": "repository.push",
        "event_id": "test-event",
        "body_base64": base64.b64encode(body).decode(),
        "signature": hmac.new(SECRET.encode(), body, "sha256").hexdigest(),
    }
    received = list(_read_retained_sourcecraft_deliveries(BytesIO(json.dumps(envelope).encode()), "course", SECRET))
    assert received == [parse_sourcecraft_push(_push(), "test-event", "course")]
    envelope["body_base64"] = base64.b64encode(body + b"\n").decode()
    with pytest.raises(click.ClickException, match="line 1"):
        list(_read_retained_sourcecraft_deliveries(BytesIO(json.dumps(envelope).encode()), "course", SECRET))
