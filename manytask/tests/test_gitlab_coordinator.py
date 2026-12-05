import json
from threading import Event
from urllib.parse import parse_qs

import httpx
import pytest

from manytask.gitlab_coordinator import CoordinatorError, GitLabCoordinator, WaitOptions
from manytask.gitlab_submissions import GitLabRunRequest
from manytask.submission_contract import RunOutcome

REVISION = "a" * 40


@pytest.mark.parametrize("scheduler_outcome", ["success", "canceled", "wrong_sha"])
def test_coordinator_waits_for_archive_and_keeps_credentials_outside_grader(scheduler_outcome: str) -> None:
    canceled = Event()
    calls: list[str] = []
    accepted: list[dict[str, list[str]]] = []
    terminal: list[dict[str, str]] = []
    registration_calls = 0

    def manytask(request: httpx.Request) -> httpx.Response:
        nonlocal registration_calls
        path = request.url.path
        calls.append(path)
        if path.endswith("/report"):
            assert request.headers["Authorization"] == "Bearer scoped-task-credential"
            accepted.append(parse_qs(request.content.decode()))
            return httpx.Response(200, json={"score": 17})
        assert request.headers["Authorization"] == "Bearer protected-coordinator"
        if path.endswith("/finish"):
            terminal.append(json.loads(request.content))
            return httpx.Response(200, json={})
        registration_calls += 1
        if registration_calls == 1:
            return httpx.Response(409, json={"error": "archive_not_ready", "archive_state": "pending"})
        return httpx.Response(
            200,
            json={
                "run_id": 41,
                "repository_id": "project-1",
                "revision_sha": REVISION,
                "task_credentials": {"hello": "scoped-task-credential"},
            },
        )

    def scheduler(request: httpx.Request) -> httpx.Response:
        calls.append(f"scheduler{request.url.path}")
        assert request.headers["Authorization"] == "Bearer scheduler-api-credential"
        assert b"scoped-task-credential" not in request.content
        assert b"protected-coordinator" not in request.content
        if request.method == "POST" and request.url.path.endswith("/runs"):
            assert request.headers["Idempotency-Key"]
            payload = json.loads(request.content)
            assert payload["revision_sha"] == REVISION
            assert payload["repository_id"] == "project-1"
            return httpx.Response(202, json={"id": "test-job"})
        if request.url.path.endswith("/cancel"):
            return httpx.Response(204)
        if scheduler_outcome == "canceled":
            canceled.set()
            return httpx.Response(200, json={"status": "running"})
        revision = REVISION if scheduler_outcome == "success" else "b" * 40
        return httpx.Response(
            200,
            json={
                "status": "finished",
                "revision_sha": revision,
                "outcome": "success",
                "results": [{"task": "hello", "verdict": "OK", "score": 17}],
            },
        )

    with (
        httpx.Client(
            base_url="https://manytask.test",
            headers={"Authorization": "Bearer protected-coordinator"},
            transport=httpx.MockTransport(manytask),
        ) as server,
        httpx.Client(
            base_url="https://scheduler.test",
            headers={"Authorization": "Bearer scheduler-api-credential"},
            transport=httpx.MockTransport(scheduler),
        ) as grader,
    ):
        run = GitLabRunRequest(
            push_id=1,
            pipeline_id="12",
            run_id="attempt-1",
            tasks=["hello"],
            config_version="config",
            checker_version="0.5",
        )
        coordinator = GitLabCoordinator(server, grader, "example", run, canceled, WaitOptions(10, 10, 0))
        if scheduler_outcome == "wrong_sha":
            with pytest.raises(CoordinatorError, match="different or incomplete revision"):
                coordinator.execute()
        else:
            assert coordinator.execute() is RunOutcome(scheduler_outcome)

    path = "/api/example/submissions/gitlab/runs"
    assert calls[:3] == [path, path, "scheduler/runs"]
    assert calls[-2:] == ["/api/example/report", f"{path}/41/finish"]
    _assert_coordinator_outcome(scheduler_outcome, calls, accepted, terminal)


def _assert_coordinator_outcome(
    scheduler_outcome: str,
    calls: list[str],
    accepted: list[dict[str, list[str]]],
    terminal: list[dict[str, str]],
) -> None:
    if scheduler_outcome == "success":
        assert accepted[0]["verdict"] == ["OK"]
        assert accepted[0]["score"] == ["17"]
        assert terminal == [{"outcome": "success", "failure_stage": None}]
    else:
        assert accepted[0]["verdict"] == ["FAIL"]
        assert "score" not in accepted[0]
        if scheduler_outcome == "canceled":
            assert "scheduler/runs/test-job/cancel" in calls
            assert terminal == [{"outcome": "canceled", "failure_stage": "grader"}]
        else:
            assert terminal == [{"outcome": "infrastructure_error", "failure_stage": "grader"}]


def test_coordinator_does_not_schedule_a_revision_without_archive() -> None:
    def pending(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"error": "archive_not_ready"})

    def unexpected(_request: httpx.Request) -> httpx.Response:
        pytest.fail("The coordinator must not invoke the grading scheduler before the archive is ready")

    with (
        httpx.Client(base_url="https://manytask.test", transport=httpx.MockTransport(pending)) as server,
        httpx.Client(base_url="https://scheduler.test", transport=httpx.MockTransport(unexpected)) as grader,
    ):
        run = GitLabRunRequest(
            push_id=1,
            pipeline_id="12",
            run_id="attempt-1",
            tasks=["hello"],
            config_version="config",
            checker_version="0.5",
        )
        coordinator = GitLabCoordinator(server, grader, "example", run, Event(), WaitOptions(0, 10, 0))
        with pytest.raises(CoordinatorError, match="configured deadline"):
            coordinator.execute()
