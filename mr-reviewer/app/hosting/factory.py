"""Build the right HostingAdapter for the configured provider."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import httpx

from app.hosting.gitlab_adapter import GitLabAdapter
from app.hosting.protocol import HostingAdapter
from app.hosting.sourcecraft_adapter import SourceCraftAdapter


def build_hosting_adapter(
    hosting_type: str,
    *,
    gitlab_token: str,
    gitlab_base_url: str,
    executor: ThreadPoolExecutor,
    retry_attempts: int = 1,
    retry_backoff_sec: float = 0.5,
    retry_max_backoff_sec: float = 10.0,
    rate_limit_threshold: float = 0.1,
    rate_limit_max_sleep_sec: float = 60.0,
    rate_limit_fallback_sleep_sec: float = 5.0,
    sourcecraft_client: httpx.AsyncClient | None = None,
    sourcecraft_base_url: str = "https://sourcecraft.dev",
    sourcecraft_organization: str = "",
) -> HostingAdapter:
    if hosting_type == "gitlab":
        return GitLabAdapter(
            token=gitlab_token,
            base_url=gitlab_base_url,
            executor=executor,
            retry_attempts=retry_attempts,
            retry_backoff_sec=retry_backoff_sec,
            retry_max_backoff_sec=retry_max_backoff_sec,
            rate_limit_threshold=rate_limit_threshold,
            rate_limit_max_sleep_sec=rate_limit_max_sleep_sec,
            rate_limit_fallback_sleep_sec=rate_limit_fallback_sleep_sec,
        )
    if hosting_type == "sourcecraft":
        if sourcecraft_client is None:
            raise ValueError("SourceCraft requires an authenticated REST client")
        return SourceCraftAdapter(
            client=sourcecraft_client, base_url=sourcecraft_base_url, organization=sourcecraft_organization
        )
    raise ValueError(f"unsupported hosting_type: {hosting_type!r}")
