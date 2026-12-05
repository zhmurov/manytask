"""Narrow protocol of the manytask calls the worker depends on."""

from __future__ import annotations

from typing import Protocol


class ManytaskReporter(Protocol):
    async def is_admin(self, course_name: str, *, token: str, rms_username: str, rms_id: str | None = None) -> bool: ...

    async def report_score(
        self,
        course_name: str,
        *,
        token: str,
        username: str,
        task: str,
        rms_id: str | None = None,
        score: int,
        allow_reduction: bool = ...,
        check_deadline: bool = ...,
    ) -> bool | int: ...
