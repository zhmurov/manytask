"""Protected GitLab coordinator for a separately authenticated grading service."""

import os
import signal
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Literal, TypeVar
from urllib.parse import quote, urlsplit

import click
import httpx
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError

from .gitlab_submissions import GitLabRunRequest
from .submission_contract import RunCompletion, RunOutcome
from .verdict import SubmissionVerdict

_HTTP_TIMEOUT = 10
_ARCHIVE_WAIT_SECONDS = 120
_GRADING_WAIT_SECONDS = 3600
_POLL_SECONDS = 2
_MAX_SHA_LENGTH = 64
_Model = TypeVar("_Model", bound=BaseModel)


class CoordinatorError(Exception):
    """The protected coordinator could not complete its work."""


class Canceled(CoordinatorError):
    """The coordinator was asked to cancel."""


class WaitExpired(CoordinatorError):
    """The configured deadline for the current operation expired."""


class StartedRun(BaseModel):
    run_id: int = Field(gt=0)
    revision_sha: str = Field(pattern=r"^[a-f0-9]{40}(?:[a-f0-9]{24})?$", max_length=_MAX_SHA_LENGTH)
    repository_id: str
    task_credentials: dict[str, str] = Field(repr=False)


class ScheduledJob(BaseModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")


class TaskResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task: str
    verdict: SubmissionVerdict
    score: int | FiniteFloat | None = None


class ScheduledResult(BaseModel):
    status: Literal["queued", "running", "finished"]
    revision_sha: str | None = None
    outcome: RunOutcome | None = None
    failure_stage: str | None = None
    results: list[TaskResult] = Field(default_factory=list, max_length=1000)


@dataclass(frozen=True)
class WaitOptions:
    archive_seconds: float = _ARCHIVE_WAIT_SECONDS
    grading_seconds: float = _GRADING_WAIT_SECONDS
    poll_seconds: float = _POLL_SECONDS


def _request(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_data: dict[str, object] | None = None,
    data: dict[str, str] | None = None,
) -> httpx.Response:
    try:
        # Never log a request body, the credential-bearing headers, or the remote error payload.
        return client.request(method, url, headers=headers, json=json_data, data=data)
    except httpx.HTTPError as error:
        raise CoordinatorError("A trusted submission service is unreachable") from error


def _decode(response: httpx.Response, model: type[_Model], *, action: str) -> _Model:
    if not response.is_success:
        raise CoordinatorError(f"{action} failed with HTTP {response.status_code}")
    try:
        return model.model_validate_json(response.content)
    except ValidationError as error:
        raise CoordinatorError(f"{action} returned an invalid response") from error


def _archive_pending(response: httpx.Response) -> bool:
    if response.status_code != httpx.codes.CONFLICT:
        return False
    try:
        data = response.json()
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("error") == "archive_not_ready"


class GitLabCoordinator:
    def __init__(
        self,
        manytask: httpx.Client,
        scheduler: httpx.Client,
        course: str,
        request: GitLabRunRequest,
        canceled: Event,
        wait: WaitOptions,
    ) -> None:
        self.manytask = manytask
        self.scheduler = scheduler
        self.course = course
        self.request = request
        self.canceled = canceled
        self.wait = wait
        self.api = f"api/{quote(course, safe='')}"
        self.runs = f"{self.api}/submissions/gitlab/runs"

    def _wait(self, deadline: float) -> None:
        seconds_left = deadline - monotonic()
        if self.canceled.is_set():
            raise Canceled("The protected coordinator was canceled")
        if seconds_left <= 0:
            raise WaitExpired("The operation exceeded its configured deadline")
        if self.canceled.wait(min(seconds_left, self.wait.poll_seconds)):
            raise Canceled("The protected coordinator was canceled")

    def _start_run(self, *, refresh: bool = False) -> StartedRun:
        deadline = monotonic() + self.wait.archive_seconds
        while refresh or not self.canceled.is_set():
            response = _request(self.manytask, "POST", self.runs, json_data=self.request.model_dump())
            if refresh or not _archive_pending(response):
                return _decode(response, StartedRun, action="GitLab run registration")
            self._wait(deadline)
        raise Canceled("Canceled before registering a checked run")

    def _poll_scheduler(self, job: ScheduledJob, run: StartedRun, *, deadline: float) -> ScheduledResult:
        while not self.canceled.is_set():
            result = _decode(
                _request(self.scheduler, "GET", f"runs/{job.id}"), ScheduledResult, action="Grading status"
            )
            if result.status == "finished":
                if result.revision_sha != run.revision_sha or result.outcome is None:
                    raise CoordinatorError("The grading job returned results for a different or incomplete revision")
                return result
            self._wait(deadline)
        raise Canceled("Canceled while waiting for grading")

    def _run_grading(self, run: StartedRun) -> ScheduledResult:
        payload = {
            **self.request.model_dump(),
            "course": self.course,
            "provider": "gitlab",
            "repository_id": run.repository_id,
            "revision_sha": run.revision_sha,
        }
        idempotency = sha256(f"{self.manytask.base_url}{self.api}|{run.run_id}|{run.revision_sha}".encode()).hexdigest()
        deadline = monotonic() + self.wait.grading_seconds
        job = _decode(
            _request(self.scheduler, "POST", "runs", headers={"Idempotency-Key": idempotency}, json_data=payload),
            ScheduledJob,
            action="Grading job setup",
        )
        try:
            return self._poll_scheduler(job, run, deadline=deadline)
        except (Canceled, WaitExpired):
            try:
                _request(self.scheduler, "POST", f"runs/{job.id}/cancel")
            except CoordinatorError:
                # The terminal outcome must still reach Manytask if the scheduler went away.
                pass
            raise

    def _task_reports(self, result: ScheduledResult) -> list[TaskResult]:
        expected = set(self.request.tasks)
        tasks = [report.task for report in result.results]
        if len(set(tasks)) != len(tasks) or not set(tasks).issubset(expected):
            raise CoordinatorError("The grading response contains duplicate or unexpected tasks")
        missing = expected.difference(tasks)
        if result.outcome is RunOutcome.SUCCESS and (
            missing or any(report.verdict is not SubmissionVerdict.OK for report in result.results)
        ):
            raise CoordinatorError("The grading response omitted successful task results")
        if any(report.verdict is SubmissionVerdict.OK and report.score is None for report in result.results):
            raise CoordinatorError("A successful grading result must include a score")
        return [*result.results, *(TaskResult(task=task, verdict=SubmissionVerdict.FAIL) for task in sorted(missing))]

    def _report_tasks(self, run: StartedRun, reports: list[TaskResult]) -> None:
        # Fetch a fresh credential after grading, which may take longer than its lifetime.
        refreshed = self._start_run(refresh=True)
        if refreshed.run_id != run.run_id or refreshed.revision_sha != run.revision_sha:
            raise CoordinatorError("GitLab run identity changed before reporting")
        for report in reports:
            credential = refreshed.task_credentials.get(report.task)
            if not credential:
                raise CoordinatorError("Manytask did not issue a credential for a registered task")
            data = {
                "contract_version": "1",
                "run_id": str(run.run_id),
                "task": report.task,
                "verdict": report.verdict.value,
            }
            if report.score is not None:
                data["score"] = str(report.score)
            response = _request(
                self.manytask,
                "POST",
                f"{self.api}/report",
                headers={"Authorization": f"Bearer {credential}"},
                data=data,
            )
            if not response.is_success:
                raise CoordinatorError(f"Task result delivery failed with HTTP {response.status_code}")

    def _get_outcome(self, run: StartedRun) -> tuple[RunCompletion, list[TaskResult], CoordinatorError | None]:
        try:
            result = self._run_grading(run)
            reports = self._task_reports(result)
            assert result.outcome is not None
            return RunCompletion(result.outcome, result.failure_stage), reports, None
        except WaitExpired:
            outcome = RunOutcome.TIMEOUT
        except Canceled:
            outcome = RunOutcome.CANCELED
        except (CoordinatorError, ValueError) as error:
            failed = (
                CoordinatorError(str(error))
                if isinstance(error, CoordinatorError)
                else CoordinatorError("The grading service returned invalid completion metadata")
            )
            return RunCompletion(RunOutcome.INFRASTRUCTURE_ERROR, "grader"), self._failed_tasks(), failed
        return RunCompletion(outcome, "grader"), self._failed_tasks(), None

    def _failed_tasks(self) -> list[TaskResult]:
        return [TaskResult(task=task, verdict=SubmissionVerdict.FAIL) for task in sorted(set(self.request.tasks))]

    def execute(self) -> RunOutcome:
        run = self._start_run()
        completion, reports, error = self._get_outcome(run)
        try:
            if reports:
                self._report_tasks(run, reports)
        finally:
            response = _request(
                self.manytask,
                "POST",
                f"{self.runs}/{run.run_id}/finish",
                json_data={"outcome": completion.outcome.value, "failure_stage": completion.failure_stage},
            )
            if not response.is_success:
                raise CoordinatorError(f"Terminal outcome delivery failed with HTTP {response.status_code}")
        if error is not None:
            raise error
        return completion.outcome


def _protected_client(url_name: str, token_name: str) -> httpx.Client:
    value = os.environ.get(url_name, "")
    token = os.environ.get(token_name, "")
    try:
        url = urlsplit(value)
        valid = (
            url.scheme == "https"
            and bool(url.hostname)
            and "@" not in url.netloc
            and not url.query
            and not url.fragment
        )
    except ValueError:
        valid = False
    if not valid or not token or any(char.isspace() for char in token):
        raise click.ClickException(f"Set {url_name} to a trusted HTTPS endpoint and configure {token_name}")
    return httpx.Client(
        base_url=value.rstrip("/") + "/",
        headers={"Authorization": f"Bearer {token}"},
        timeout=_HTTP_TIMEOUT,
        follow_redirects=False,
        trust_env=False,
    )


@click.command()
@click.argument("course")
@click.argument("request_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--archive-seconds", type=click.IntRange(min=1), default=_ARCHIVE_WAIT_SECONDS)
@click.option("--grading-seconds", type=click.IntRange(min=1), default=_GRADING_WAIT_SECONDS)
def main(course: str, request_file: Path, archive_seconds: int, grading_seconds: int) -> None:
    try:
        request = GitLabRunRequest.model_validate_json(request_file.read_bytes())
    except (OSError, ValidationError) as error:
        raise click.ClickException("Invalid trusted GitLab run request") from error
    canceled = Event()

    def cancel(_signum: int, _frame: object) -> None:
        canceled.set()

    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGINT, cancel)
    try:
        with (
            _protected_client("MANYTASK_COORDINATOR_URL", "MANYTASK_GITLAB_SUBMISSION_REPORTER_TOKEN") as manytask,
            _protected_client("MANYTASK_GRADING_SCHEDULER_URL", "MANYTASK_GRADING_SCHEDULER_TOKEN") as scheduler,
        ):
            if manytask.base_url.host == scheduler.base_url.host and manytask.base_url.port == scheduler.base_url.port:
                raise click.ClickException("Configure the grading scheduler on its own trusted HTTPS origin")
            outcome = GitLabCoordinator(
                manytask, scheduler, course, request, canceled, WaitOptions(archive_seconds, grading_seconds)
            ).execute()
    except CoordinatorError as error:
        raise click.ClickException(str(error)) from error
    click.echo(f"Submission run outcome: {outcome.value}")
    if outcome is not RunOutcome.SUCCESS:
        click.get_current_context().exit(1)


if __name__ == "__main__":
    main()
