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
