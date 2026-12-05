from typing import Any

import httpx

from app.hosting.sourcecraft_adapter import SourceCraftReader

PULL: dict[str, Any] = {
    "id": "pull-id",
    "slug": "7",
    "title": "Solution",
    "author": {"id": "student-id", "slug": "student-slug"},
    "status": "open",
    "source": {"ref": "refs/heads/solution", "sha": "abc"},
    "target": {"ref": "refs/heads/main", "sha": "def"},
    "labels": [{"id": "label-id", "name": "review needed"}],
}


async def test_read_sourcecraft_scopes_repos_and_maps_pull_state() -> None:
    seen: list[tuple[str, str]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        seen.append((path, str(request.url.query)))
        if path == "/orgs/school/repos":
            if request.url.params.get("page_token"):
                return httpx.Response(200, json={"repositories": [{"id": "repo-id", "slug": "course-st-anna"}]})
            return httpx.Response(
                200, json={"repositories": [{"id": "other", "slug": "course-staff-anna"}], "next_page_token": "2"}
            )
        if path == "/repos/id:repo-id/pulls":
            assert request.url.params.get("filter") == "status=open"
            return httpx.Response(200, json={"pull_requests": [PULL]})
        if path == "/pulls/id:pull-id":
            return httpx.Response(200, json=PULL)
        if path.endswith("/files"):
            return httpx.Response(
                200,
                json={"files": [{"filename": "new", "previous_filename": "old", "status": "renamed", "patch": "@@"}]},
            )
        if path.endswith("/merge-checks"):
            return httpx.Response(
                200, json={"ci_workflows": [{"status": "success"}, {"status": "failed", "disabled": True}]}
            )
        if path.endswith("/comments"):
            return httpx.Response(
                200,
                json={
                    "pull_request_comments": [
                        {
                            "id": "comment-id",
                            "author": {"id": "teacher-id", "slug": "teacher"},
                            "is_published": True,
                            "created_at": "2026-12-05T00:00:00Z",
                            "body": "score 5",
                        }
                    ]
                },
            )
        raise AssertionError(path)

    async with httpx.AsyncClient(base_url="https://api.example.test", transport=httpx.MockTransport(respond)) as http:
        adapter = SourceCraftReader(client=http, base_url="https://source.example.test", organization="school")
        pulls = await adapter.list_open_mrs("school/course-st", "review needed")
        assert len(pulls) == 1
        pull = pulls[0]
        assert pull.author_id == "student-id"
        assert pull.source_branch == "solution"
        assert (await adapter.get_changes(pull))[0].old_path == "old"
        assert (await adapter.get_pipeline_status(pull)).state == "success"
        assert (await adapter.get_comments(pull))[0].author_id == "teacher-id"
    assert all("other" not in path for path, _query in seen)
