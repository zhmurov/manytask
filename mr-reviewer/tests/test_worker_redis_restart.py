"""A restarted worker recovers work using a real Redis server."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from redis.asyncio import Redis

from app.checklist import ChecklistPublisher, ChecklistRunner, SummaryRenderer
from app.config import Settings
from app.hosting import Comment, MergeRequest
from app.models import CourseConfig
from app.observability import Metrics
from app.storage import CourseStore, ProcessedCommentStore
from app.worker.loop import WorkerLoop
from app.worker.score import ScoreProcessor
from tests._fakes import FakeHostingAdapter, FakeManytaskClient

BOT = "review-bot"
TASK = "addition"
CONFIRMED = 1
IN_PROGRESS = 2


def worker(redis: Redis, hosting: FakeHostingAdapter, manytask: FakeManytaskClient) -> WorkerLoop:
    return WorkerLoop(
        course_store=CourseStore(redis),
        hosting=hosting,
        runner=ChecklistRunner(hosting=hosting, sandbox=None),
        publisher=ChecklistPublisher(
            hosting=hosting, renderer=SummaryRenderer(), bot_username=BOT, label_processed="reviewed", label_fail="fix"
        ),
        score_processor=ScoreProcessor(
            hosting=hosting, manytask=manytask, processed_store=ProcessedCommentStore(redis), bot_username=BOT
        ),
        settings=Settings(poll_interval_sec=300.0, per_mr_timeout_sec=10.0),
        metrics=Metrics(),
    )


@pytest.mark.parametrize("accepted_before_disconnect", [False, True], ids=["unaccepted", "accepted-without-ack"])
async def test_worker_retries_only_unconfirmed_score_after_restart(
    monkeypatch: pytest.MonkeyPatch, accepted_before_disconnect: bool
) -> None:
    url = os.getenv("MANYTASK_TEST_REDIS_URL")
    if url is None:
        pytest.skip("Set MANYTASK_TEST_REDIS_URL to an isolated Redis test service")
    course = f"redis-restart-{uuid4().hex}"
    group = f"{course}/students"
    merge_request = MergeRequest(
        project_id=1,
        mr_iid=7,
        sha="review-head",
        web_url="https://gitlab.example.test/student/addition/-/merge_requests/7",
        source_branch="addition",
        target_branch="main",
        author_username="student",
        labels=(TASK,),
        title="Addition solution",
        project_path_with_namespace="student/addition",
    )
    hosting = FakeHostingAdapter()
    hosting.open_mrs[group, TASK] = [merge_request]
    hosting.notes = [
        Comment(id=comment_id, author_username="teacher", body=f"Score: {score}", created_at=datetime.now(timezone.utc))
        for comment_id, score in ((CONFIRMED, 40), (IN_PROGRESS, 85))
    ]
    first_client = FakeManytaskClient()
    first_client.admins.add("teacher")
    second_client = FakeManytaskClient()
    second_client.admins.add("teacher")
    report_started = asyncio.Event()
    first_report = first_client.report_score

    async def interrupt_report(
        course_name: str,
        *,
        token: str,
        username: str,
        task: str,
        score: int,
        allow_reduction: bool,
        check_deadline: bool,
    ) -> int:
        if accepted_before_disconnect:
            await first_report(
                course_name,
                token=token,
                username=username,
                task=task,
                score=score,
                allow_reduction=allow_reduction,
                check_deadline=check_deadline,
            )
        report_started.set()
        await asyncio.Future()
        raise AssertionError("The first worker should have been cancelled")

    monkeypatch.setattr(first_client, "report_score", AsyncMock(side_effect=interrupt_report))
    config = CourseConfig.model_validate(
        {
            "gitlab_group": group,
            "score_comment_pattern": "Score: {score}",
            "tasks": [{"name": TASK, "checklist": [{"type": "pipeline_passed"}]}],
        }
    )
    mr_id = str(merge_request.mr_iid)
    async with Redis.from_url(url, decode_responses=True) as verification:
        try:
            async with Redis.from_url(url, decode_responses=True) as original:
                await CourseStore(original).upsert_course(course, config, course_token="fixture-token")
                processed = ProcessedCommentStore(original)
                await processed.mark_processed(course, mr_id, str(CONFIRMED))
                polling = asyncio.create_task(worker(original, hosting, first_client).run_cycle())
                try:
                    await asyncio.wait_for(report_started.wait(), timeout=5.0)
                finally:
                    polling.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await polling

            processed = ProcessedCommentStore(verification)
            assert await processed.is_processed(course, mr_id, str(CONFIRMED))
            assert not await processed.is_processed(course, mr_id, str(IN_PROGRESS))
            assert [report["score"] for report in first_client.reported] == ([85] if accepted_before_disconnect else [])

            async with Redis.from_url(url, decode_responses=True) as restarted:
                replacement = worker(restarted, hosting, second_client)
                await replacement.run_cycle()
                assert await processed.is_processed(course, mr_id, str(IN_PROGRESS))
                await replacement.run_cycle()

            assert [report["score"] for report in second_client.reported] == [85]
        finally:
            await CourseStore(verification).delete_course(course)
            await verification.delete(f"{ProcessedCommentStore.KEY_PREFIX}{course}:{mr_id}")
