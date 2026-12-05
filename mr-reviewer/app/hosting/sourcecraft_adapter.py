"""Read pull requests through the published SourceCraft REST API."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime
from typing import Any
from urllib.parse import quote

import httpx

from app.hosting.anchor import has_anchor, make_anchor_marker
from app.hosting.models import Comment, FileChange, MergeRequest, PipelineState, PipelineStatus

_RUN_STATES: dict[str, PipelineState] = {
    "created": "pending",
    "prepared": "pending",
    "processing": "running",
    "success": "success",
    "failed": "failed",
    "canceled": "canceled",
    "timeout": "failed",
    "rejected": "failed",
    "skipped": "skipped",
    "awaiting_approval": "manual",
}
_STATE_ORDER: tuple[PipelineState, ...] = ("failed", "canceled", "running", "pending", "manual", "skipped", "success")


def _quoted(provider_id: int | str) -> str:
    return quote(str(provider_id), safe="")


def _pull_path(mr: MergeRequest) -> str:
    return f"pulls/id:{_quoted(mr.mr_iid)}"


def _comment(item: dict[str, Any]) -> Comment:
    return Comment(
        id=str(item["id"]),
        author_username=item["author"]["slug"],
        body=item["body"],
        created_at=datetime.fromisoformat(item["created_at"]),
        author_id=item["author"]["id"],
    )


class SourceCraftReader:
    def __init__(self, *, client: httpx.AsyncClient, base_url: str, organization: str) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", organization):
            raise ValueError("SourceCraft requires a valid organization slug")
        self._organization = organization

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response = await self._client.request(method, path, **kwargs)
        response.raise_for_status()
        result: dict[str, Any] = response.json()
        return result

    async def _pages(self, path: str, field: str, **filters: str) -> AsyncIterator[dict[str, Any]]:
        params = dict(filters)
        seen: set[str] = set()
        while True:
            page = await self._request("GET", path, params=params)
            for item in page.get(field, []):
                yield item
            token = page.get("next_page_token")
            if not token:
                return
            if token in seen:
                raise RuntimeError(f"SourceCraft repeated the page token for {field}")
            seen.add(token)
            params = {**filters, "page_token": token}

    async def list_open_mrs(self, group_path: str, label: str) -> list[MergeRequest]:
        organization, separator, prefix = group_path.partition("/")
        if not separator:
            prefix = organization
        elif organization != self._organization:
            raise ValueError("The SourceCraft course belongs to a different organization")
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", prefix):
            raise ValueError("SourceCraft requires a student repository prefix")
        open_pulls = []
        async for repo in self._pages(f"orgs/{self._organization}/repos", "repositories"):
            if not repo["slug"].startswith(f"{prefix}-"):
                continue
            path = f"{self._organization}/{repo['slug']}"
            async for pull in self._pages(
                f"repos/id:{_quoted(repo['id'])}/pulls", "pull_requests", filter="status=open"
            ):
                labels = tuple(entry["name"] for entry in pull.get("labels", ()))
                if pull.get("status") == "open" and label in labels:
                    open_pulls.append(self._to_mr(repo, path, pull, labels))
        return open_pulls

    def _to_mr(self, repo: dict[str, Any], path: str, pull: dict[str, Any], labels: tuple[str, ...]) -> MergeRequest:
        return MergeRequest(
            project_id=str(repo["id"]),
            mr_iid=str(pull["id"]),
            sha=pull["source"]["sha"],
            web_url=f"{self._base_url}/{path}/pulls/{_quoted(pull['slug'])}",
            source_branch=pull["source"]["ref"].removeprefix("refs/heads/"),
            target_branch=pull["target"]["ref"].removeprefix("refs/heads/"),
            author_username=pull["author"]["slug"],
            labels=labels,
            title=pull["title"],
            project_path_with_namespace=path,
            author_id=pull["author"]["id"],
        )

    async def get_changes(self, mr: MergeRequest) -> list[FileChange]:
        return [
            FileChange(
                old_path=item.get("previous_filename") or item["filename"],
                new_path=item["filename"],
                new_file=item["status"] == "added",
                renamed_file=item["status"] == "renamed",
                deleted_file=item["status"] == "removed",
                diff=item.get("patch", ""),
            )
            async for item in self._pages(f"{_pull_path(mr)}/files", "files")
        ]

    async def get_pipeline_status(self, mr: MergeRequest) -> PipelineStatus:
        path = _pull_path(mr)
        before = await self._request("GET", path)
        if before["source"]["sha"] != mr.sha:
            return PipelineStatus(None, "none", None, None)
        checked = await self._request("GET", f"{path}/merge-checks")
        after = await self._request("GET", path)
        if after["source"]["sha"] != mr.sha:
            return PipelineStatus(None, "none", None, None)
        states = {
            _RUN_STATES.get(check.get("status", ""), "none")
            for check in checked.get("ci_workflows", [])
            if not check.get("disabled")
        }
        if not states or "none" in states:
            return PipelineStatus(None, "none", None, None)
        state = next(state for state in _STATE_ORDER if state in states)
        return PipelineStatus(None, state, mr.web_url, None)

    async def _published_comments(self, mr: MergeRequest) -> AsyncIterator[dict[str, Any]]:
        async for item in self._pages(f"{_pull_path(mr)}/comments", "pull_request_comments"):
            if item.get("is_published") and not item.get("is_deleted"):
                yield item

    async def get_comments(self, mr: MergeRequest, since_id: int | None = None) -> list[Comment]:
        comments = sorted(
            [_comment(item) async for item in self._published_comments(mr)],
            key=lambda comment: (comment.created_at, str(comment.id)),
        )
        if since_id is None:
            return comments
        for index, comment in enumerate(comments):
            if str(comment.id) == str(since_id):
                return comments[index + 1 :]
        return comments


class SourceCraftAdapter(SourceCraftReader):
    async def post_or_update_comment(
        self,
        mr: MergeRequest,
        anchor_tag: str,
        body: str,
        *,
        only_from_author: str | None = None,
    ) -> Comment:
        actor = await self._request("GET", "user")
        if only_from_author is not None and actor["username"] != only_from_author:
            raise ValueError("SourceCraft reviewer credential does not belong to the configured bot")
        anchored_body = f"{make_anchor_marker(anchor_tag)}\n{body}"
        async for item in self._published_comments(mr):
            if item["author"]["id"] == actor["id"] and has_anchor(item["body"], anchor_tag):
                if item["body"] == anchored_body:
                    return _comment(item)
                changed = await self._request(
                    "PATCH", f"pull_comments/id:{_quoted(item['id'])}", json={"body": anchored_body}
                )
                return _comment(changed)
        created = await self._request(
            "POST", f"{_pull_path(mr)}/comments", json={"body": anchored_body, "publish": True}
        )
        return _comment(created)

    async def _change_labels(self, mr: MergeRequest, labels: list[str], *, add: bool) -> MergeRequest:
        path = f"repos/id:{_quoted(mr.project_id)}/labels"
        available = {item["name"]: item["id"] async for item in self._pages(path, "items")}
        requested = tuple(dict.fromkeys(labels))
        if add:
            for label in requested:
                if label not in available:
                    created = await self._request("POST", path, json={"name": label})
                    available[label] = created["id"]
        label_ids = [available[label] for label in requested if label in available]
        if not label_ids:
            return mr
        response = await self._request("POST" if add else "DELETE", f"{_pull_path(mr)}/labels", json={"ids": label_ids})
        return replace(mr, labels=tuple(item["name"] for item in response.get("labels", ())))

    async def add_labels(self, mr: MergeRequest, labels: list[str]) -> MergeRequest:
        return await self._change_labels(mr, labels, add=True)

    async def remove_labels(self, mr: MergeRequest, labels: list[str]) -> MergeRequest:
        return await self._change_labels(mr, labels, add=False)
