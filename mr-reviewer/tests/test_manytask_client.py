"""Manytask ping response and transport contracts."""

from __future__ import annotations

import httpx
import pytest
import respx

from app.manytask.client import ManytaskClient
from app.manytask.errors import (
    ManytaskCourseNotFound,
    ManytaskTokenForbidden,
    ManytaskUnavailable,
)


@pytest.fixture
async def client() -> ManytaskClient:
    return ManytaskClient(base_url="http://manytask.test", timeout_sec=1.0)


class TestPingSuccess:
    @respx.mock
    async def test_ping_200_returns_silently(self, client: ManytaskClient) -> None:
        route = respx.get("http://manytask.test/api/python-101/ping").mock(
            return_value=httpx.Response(
                200,
                json={"course": "python-101", "ok": True},
            )
        )

        await client.ping("python-101", token="tok-good")

        assert route.called
        sent_auth = route.calls.last.request.headers.get("authorization")
        assert sent_auth == "Bearer tok-good"


class TestPingErrors:
    @pytest.mark.parametrize(
        ("status", "course", "token", "expected"),
        [
            pytest.param(403, "python-101", "tok-bad", ManytaskTokenForbidden, id="forbidden"),
            pytest.param(404, "no-such", "tok", ManytaskCourseNotFound, id="missing-course"),
            pytest.param(500, "python-101", "tok", ManytaskUnavailable, id="service-error"),
        ],
    )
    @respx.mock
    async def test_classifies_http_failure(
        self, client: ManytaskClient, status: int, course: str, token: str, expected: type[Exception]
    ) -> None:
        respx.get(f"http://manytask.test/api/{course}/ping").mock(return_value=httpx.Response(status))

        with pytest.raises(expected):
            await client.ping(course, token=token)

    @respx.mock
    async def test_timeout_raises_unavailable(self, client: ManytaskClient) -> None:
        respx.get("http://manytask.test/api/python-101/ping").mock(side_effect=httpx.TimeoutException("slow"))

        with pytest.raises(ManytaskUnavailable):
            await client.ping("python-101", token="tok")

    @respx.mock
    async def test_connect_error_raises_unavailable(
        self,
        client: ManytaskClient,
    ) -> None:
        respx.get("http://manytask.test/api/python-101/ping").mock(side_effect=httpx.ConnectError("nope"))

        with pytest.raises(ManytaskUnavailable):
            await client.ping("python-101", token="tok")
