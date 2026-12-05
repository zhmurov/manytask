"""FastAPI application factory and lifespan wiring."""

import asyncio
import base64
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress

import httpx
from fastapi import FastAPI
from loguru import logger
from redis.asyncio import Redis

from app.api import courses, health
from app.api import metrics as metrics_routes
from app.checklist import ChecklistPublisher, ChecklistRunner, SummaryRenderer
from app.checklist.sandbox import RunSandbox
from app.config import Settings, get_settings
from app.hosting import build_hosting_adapter
from app.manytask import ManytaskClient, TokenAuthCache
from app.observability import Metrics, configure_logging
from app.storage import CourseStore, ProcessedCommentStore
from app.worker import ScoreProcessor, WorkerLoop


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = get_settings()
    configure_logging(settings)
    logger.info(
        "mr-reviewer starting up; manytask={} redis={} gitlab={}",
        settings.manytask_base_url,
        settings.redis_url,
        settings.gitlab_base_url,
    )

    redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
    metrics = Metrics()
    manytask = ManytaskClient(
        base_url=settings.manytask_base_url,
        timeout_sec=settings.manytask_request_timeout_sec,
        metrics=metrics,
        retry_attempts=settings.manytask_retry_attempts,
        retry_backoff_sec=settings.manytask_retry_backoff_sec,
        retry_max_backoff_sec=settings.manytask_retry_max_backoff_sec,
    )
    course_store = CourseStore(redis)
    auth_cache = TokenAuthCache(redis, ttl_sec=settings.ping_cache_ttl_sec)

    hosting_executor = ThreadPoolExecutor(
        max_workers=settings.hosting_executor_workers,
        thread_name_prefix="mrr-hosting",
    )
    sourcecraft_http = None
    if settings.hosting_type == "sourcecraft":
        if not settings.sourcecraft_token or not settings.sourcecraft_organization:
            raise ValueError("Configure BOT_SOURCECRAFT_TOKEN and BOT_SOURCECRAFT_ORGANIZATION")
        sourcecraft_http = httpx.AsyncClient(
            base_url=settings.sourcecraft_api_url,
            headers={"Authorization": f"Bearer {settings.sourcecraft_token}"},
            timeout=30,
        )
    hosting_adapter = build_hosting_adapter(
        settings.hosting_type,
        sourcecraft_client=sourcecraft_http,
        sourcecraft_organization=settings.sourcecraft_organization,
        gitlab_token=settings.gitlab_token,
        gitlab_base_url=settings.gitlab_base_url,
        executor=hosting_executor,
        retry_attempts=settings.gitlab_retry_attempts,
        retry_backoff_sec=settings.gitlab_retry_backoff_sec,
        retry_max_backoff_sec=settings.gitlab_retry_max_backoff_sec,
        rate_limit_threshold=settings.gitlab_rate_limit_threshold,
        rate_limit_max_sleep_sec=settings.gitlab_rate_limit_max_sleep_sec,
        rate_limit_fallback_sleep_sec=settings.gitlab_rate_limit_fallback_sleep_sec,
    )

    processed_store = ProcessedCommentStore(redis)

    git_auth_header = None
    if sourcecraft_http is not None:
        sourcecraft_auth = base64.b64encode(f"git:{settings.sourcecraft_token}".encode()).decode()
        git_auth_header = f"Authorization: Basic {sourcecraft_auth}"
    sandbox = RunSandbox(
        hosting=hosting_adapter,
        gitlab_base_url=settings.gitlab_base_url if sourcecraft_http is None else "https://git.sourcecraft.dev",
        gitlab_token=settings.gitlab_token if sourcecraft_http is None else settings.sourcecraft_token,
        git_auth_header=git_auth_header,
        manytask_base_url=settings.manytask_base_url,
        timeout_sec=settings.run_step_timeout_sec,
    )
    runner = ChecklistRunner(hosting=hosting_adapter, sandbox=sandbox, metrics=metrics)
    publisher = ChecklistPublisher(
        hosting=hosting_adapter,
        renderer=SummaryRenderer(),
        bot_username=settings.bot_username,
        label_processed=settings.bot_label_processed,
        label_fail=settings.bot_label_fail,
    )
    score_processor = ScoreProcessor(
        hosting=hosting_adapter,
        manytask=manytask,
        processed_store=processed_store,
        bot_username=settings.bot_username,
    )
    worker = WorkerLoop(
        course_store=course_store,
        hosting=hosting_adapter,
        runner=runner,
        publisher=publisher,
        score_processor=score_processor,
        settings=settings,
        metrics=metrics,
    )

    app.state.settings = settings
    app.state.redis = redis
    app.state.manytask = manytask
    app.state.course_store = course_store
    app.state.auth_cache = auth_cache
    app.state.metrics = metrics
    app.state.worker = worker
    app.state.worker_task = asyncio.create_task(worker.poll_forever())

    try:
        yield
    finally:
        logger.info("mr-reviewer shutting down")
        app.state.worker_task.cancel()
        with suppress(asyncio.CancelledError):
            await app.state.worker_task
        if sourcecraft_http is not None:
            await sourcecraft_http.aclose()
        await manytask.aclose()
        await redis.aclose()
        hosting_executor.shutdown(wait=True, cancel_futures=True)


def create_app() -> FastAPI:
    app = FastAPI(title="manytask-mr-reviewer", lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(courses.router)
    app.include_router(metrics_routes.router)
    return app


app = create_app()
