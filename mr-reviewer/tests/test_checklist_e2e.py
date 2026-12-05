"""End-to-end test of ChecklistRunner + ChecklistPublisher over real GitLabAdapter."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import responses

from app.checklist import ChecklistPublisher, ChecklistRunner
from app.checklist.render import SummaryRenderer
from app.checklist.sandbox import RunSandbox
from app.checklist.step import CheckContext
from app.hosting.gitlab_adapter import GitLabAdapter
from app.hosting.models import MergeRequest
from app.models import (
    FolderStructureStep as FolderStructureConfig,
)
from app.models import (
    ForbiddenFilesStep as ForbiddenFilesConfig,
)
from app.models import (
    PipelinePassedStep as PipelinePassedConfig,
)
from app.models import (
    RunStep as RunStepConfig,
)
from app.models import (
    TaskConfig,
)

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git binary required for e2e test")


def _run(args: list[str]) -> None:
    subprocess.run(args, check=True, capture_output=True)


@pytest.fixture
def bare_remote_for_e2e(tmp_path: Path) -> Path:
    upstream = tmp_path / "upstream.git"
    _run(["git", "init", "--bare", "-b", "main", str(upstream)])

    work = tmp_path / "work"
    _run(["git", "init", "-b", "main", str(work)])
    _run(["git", "-C", str(work), "config", "user.email", "t@t"])
    _run(["git", "-C", str(work), "config", "user.name", "t"])
    (work / "tasks" / "task-1").mkdir(parents=True)
    (work / "tasks" / "task-1" / "main.py").write_text("print('hi')\n")
    _run(["git", "-C", str(work), "add", "."])
    _run(["git", "-C", str(work), "commit", "-m", "initial"])
    _run(["git", "-C", str(work), "checkout", "-b", "task-1"])
    _run(["git", "-C", str(work), "remote", "add", "origin", str(upstream)])
    _run(["git", "-C", str(work), "push", "origin", "main", "task-1"])
    return upstream


def _mr_json(*, iid: int = 7, project_id: int = 42) -> dict[str, Any]:
    return {
        "id": 1000 + iid,
        "iid": iid,
        "project_id": project_id,
        "title": "task-1: solution",
        "sha": "HEAD",
        "web_url": f"https://gitlab.test/group/proj/-/merge_requests/{iid}",
        "source_branch": "task-1",
        "target_branch": "main",
        "labels": ["review-needed"],
        "author": {"username": "student"},
        "state": "opened",
    }


async def test_checklist_publishes_and_updates_only_the_bot_comment(
    gitlab_adapter: GitLabAdapter,
    mock_gitlab: responses.RequestsMock,
    bare_remote_for_e2e: Path,
    bot_username: str,
) -> None:
    project_id, iid = 42, 7
    path = f"https://gitlab.test/api/v4/projects/{project_id}/merge_requests/{iid}"
    mr_body = _mr_json(iid=iid, project_id=project_id)
    anchor = "<!-- mr-reviewer:checklist:task-1 -->"
    student_note = {
        "id": 42,
        "body": f"{anchor}\nstudent comment",
        "author": {"username": "student"},
        "created_at": "2026-05-01T10:00:00.000Z",
        "system": False,
    }
    bot_note = {
        **student_note,
        "id": 555,
        "body": f"{anchor}\nchecklist summary",
        "author": {"username": bot_username},
    }
    mock_gitlab.get(
        f"{path}/pipelines",
        json=[{"id": 9001, "status": "success", "sha": "HEAD", "web_url": "x"}],
    )
    mock_gitlab.get(
        f"{path}/changes",
        json={
            **mr_body,
            "changes": [
                {
                    "old_path": "tasks/task-1/main.py",
                    "new_path": "tasks/task-1/main.py",
                    "new_file": False,
                    "renamed_file": False,
                    "deleted_file": False,
                    "diff": "@@",
                }
            ],
        },
    )
    mock_gitlab.get(f"{path}/notes", json=[student_note])
    mock_gitlab.post(f"{path}/notes", json=bot_note, status=201)
    mock_gitlab.get(f"{path}/notes", json=[student_note, bot_note])
    mock_gitlab.put(f"{path}/notes/555", json=bot_note)
    mock_gitlab.put(path, json={**mr_body, "labels": ["checklist"]})
    mr = MergeRequest(
        project_id=project_id,
        mr_iid=iid,
        sha="HEAD",
        web_url=f"https://gitlab.test/group/proj/-/merge_requests/{iid}",
        source_branch="task-1",
        target_branch="main",
        author_username="student",
        labels=("review-needed",),
        title="task-1: solution",
        project_path_with_namespace=str(bare_remote_for_e2e),
    )
    sandbox = RunSandbox(
        hosting=gitlab_adapter,
        gitlab_base_url="file://",
        gitlab_token="ignored",
        manytask_base_url="http://manytask.test",
        timeout_sec=5.0,
        env_whitelist_extra={},
        clone_url_builder=lambda _mr: f"file://{bare_remote_for_e2e}",
    )
    runner = ChecklistRunner(hosting=gitlab_adapter, sandbox=sandbox)
    publisher = ChecklistPublisher(
        hosting=gitlab_adapter,
        renderer=SummaryRenderer(),
        bot_username=bot_username,
        label_processed="checklist",
        label_fail="fix it",
    )
    task = TaskConfig(
        name="task-1",
        checklist=[
            PipelinePassedConfig(),
            ForbiddenFilesConfig(extensions=[".pyc"]),
            FolderStructureConfig(required_path="tasks/task-1"),
            RunStepConfig(command="echo hello"),
        ],
    )

    results = await runner.run(task, mr, CheckContext(course_name="python-101", course_token="fixture-token"))
    assert len(results) == len(task.checklist)
    assert all(result.passed for result in results), [(result.name, result.message) for result in results]
    await publisher.publish(mr=mr, task_name=task.name, results=results)
    await publisher.publish(mr=mr, task_name=task.name, results=results)

    notes_written = [
        call.request
        for call in mock_gitlab.calls
        if call.request.method in {"POST", "PUT"} and "/notes" in call.request.url
    ]
    assert [(request.method, request.url) for request in notes_written] == [
        ("POST", f"{path}/notes"),
        ("PUT", f"{path}/notes/555"),
    ]
    for request in notes_written:
        body = json.loads(request.body)
        assert anchor in body["body"]
        assert "hello" in body["body"]
