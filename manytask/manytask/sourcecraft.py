from __future__ import annotations

import base64
import logging
import os
import subprocess
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import grpc
import httpx
from tenacity import (
    RetryCallState,
    before_sleep_log,
    retry,
    retry_if_result,
    stop_after_attempt,
    wait_exponential,
)
from yandex.cloud.iam.v1.iam_token_service_pb2_grpc import IamTokenServiceStub
from yandex.cloud.iam.v1.yandex_passport_user_account_service_pb2 import GetUserAccountByLoginRequest
from yandex.cloud.iam.v1.yandex_passport_user_account_service_pb2_grpc import YandexPassportUserAccountServiceStub
from yandexcloud._sdk import SDK

from .abstract import RmsApi, RmsApiException, RmsUser
from .course import Course, CourseRepository, ProtectedBranchSettings
from .utils.sourcecraft import normalize_string

logger = logging.getLogger(__name__)


# HTTP statuses for which POST /roles is retried. 429 = rate limit; 502/503/504
# = transient gateway errors (observed in prod - one push had 400 then 504,
# leaving the role assignment broken). 4xx (other than 429) is a client bug
# - retrying won't help.
_RETRY_STATUSES = frozenset(
    {HTTPStatus.TOO_MANY_REQUESTS, HTTPStatus.BAD_GATEWAY, HTTPStatus.SERVICE_UNAVAILABLE, HTTPStatus.GATEWAY_TIMEOUT}
)


def _is_transient(response: httpx.Response) -> bool:
    return response.status_code in _RETRY_STATUSES


def _return_last_response(retry_state: RetryCallState) -> httpx.Response:
    """After exhausting retries, return the last response instead of raising RetryError.

    Caller inspects response.status_code / body to build a meaningful error.
    """
    assert retry_state.outcome is not None
    return retry_state.outcome.result()


@dataclass
class SourceCraftConfig:
    """Configuration for Sourcecraft API connection and course settings."""

    base_url: str
    api_url: str
    org_slug: str
    service_account_key: dict[str, Any] | None = None
    oauth_token: str | None = None
    dry_run: bool = False

    def __post_init__(self) -> None:
        if self.service_account_key and self.oauth_token:
            raise ValueError("SourceCraftConfig: specify either service_account_key or oauth_token, not both")
        if not self.service_account_key and not self.oauth_token:
            raise ValueError("SourceCraftConfig: either service_account_key or oauth_token must be provided")


class SourceCraftApi(RmsApi):
    def __init__(
        self,
        config: SourceCraftConfig,
    ):
        """Initialize Sourcecraft API client with configuration.

        :param config: SourcecraftConfig instance containing all necessary settings
        """
        self.dry_run = config.dry_run
        self._base_url = config.base_url
        self._org_slug = config.org_slug

        self._client = httpx.Client(
            base_url=config.api_url,
            timeout=30.0,
        )
        if config.service_account_key:
            self._sdk = SDK(service_account_key=config.service_account_key)
        else:
            self._sdk = SDK(token=config.oauth_token)

        self._iam_token: str | None = None
        self._iam_token_last_issued: datetime | None = None

        logger.info(f"Initializing SourcecraftApi with base_url: {self.base_url}")

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        kwargs.setdefault("headers", {}).update(self._request_headers)
        try:
            return self._client.request(method, path, **kwargs)
        except httpx.TransportError as error:
            raise RmsApiException("The SourceCraft service could not be reached") from error

    @property
    def iam_token(self) -> str:
        if (
            self._iam_token is None
            or self._iam_token_last_issued is None
            or self._iam_token_last_issued < datetime.now() - timedelta(hours=1)
        ):
            self._iam_token = self._get_iam_token()
            self._iam_token_last_issued = datetime.now()
        return self._iam_token

    def _get_iam_token(self) -> str:
        token_requester = self._sdk._channels._token_requester
        client = self._sdk.client(IamTokenServiceStub)
        try:
            response = client.Create(token_requester.get_token_request())  # type: ignore
        except grpc.RpcError as e:
            raise RmsApiException(f"Failed to get IAM token: {e}") from e
        return response.iam_token

    @property
    def _request_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.iam_token}",
            "Content-Type": "application/json",
        }

    def _get_repo(
        self,
        repo_slug: str,
    ) -> httpx.Response:
        return self._request("GET", f"repos/{self._org_slug}/{repo_slug}")

    def _create_repo(
        self,
        repo_slug: str,
        visibility: str,
        create_readme: bool = False,
        *,
        default_branch: str = "main",
        description: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        payload: dict[str, Any] = {
            "name": repo_slug,
            "slug": repo_slug,
            "visibility": visibility,
            "init_settings": {"create_readme": create_readme, "default_branch": default_branch},
        }
        if description is not None:
            payload["description"] = description
        response = self._request("POST", f"orgs/{self._org_slug}/repos", json=payload)
        if response.status_code == HTTPStatus.CREATED:
            created: dict[str, Any] = response.json()
            return created, True
        data = response.json()
        # A reserved or inaccessible slug is not evidence that our repository exists.
        if HTTPStatus.BAD_REQUEST <= response.status_code < HTTPStatus.INTERNAL_SERVER_ERROR:
            if data.get("error_code") == "SlugIsNotAvailable":
                existing_repo = self._get_repo(repo_slug)
                if existing_repo.status_code == HTTPStatus.OK:
                    existing: dict[str, Any] = existing_repo.json()
                    return existing, False
        raise RmsApiException(f"Failed to create repo (HTTP {response.status_code}): {data}")

    def _git_https_url(self, repo: dict[str, Any]) -> str:
        raw = repo.get("clone_url", {}).get("https", "")
        url = urlsplit(raw)
        if (
            url.scheme != "https"
            or url.netloc not in {"git.sourcecraft.dev", "git@git.sourcecraft.dev"}
            or url.path != f"/{self._org_slug}/{repo.get('slug')}.git"
            or url.query
            or url.fragment
        ):
            raise RmsApiException("SourceCraft supplied an unexpected repository clone URL")
        return f"https://git.sourcecraft.dev{url.path}"

    def _git(self, *args: str, cwd: Path) -> None:
        credential = base64.b64encode(f"git:{self.iam_token}".encode()).decode()
        git_env = {
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "http.https://git.sourcecraft.dev/.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {credential}",
            "GIT_CONFIG_KEY_1": "http.followRedirects",
            "GIT_CONFIG_VALUE_1": "false",
        }
        try:
            subprocess.run(
                ["git", *args],
                cwd=cwd,
                env=git_env,
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RmsApiException(f"SourceCraft repository history setup failed during git {args[0]}") from exc

    def _copy_history(self, source: dict[str, Any], destination: dict[str, Any]) -> None:
        source_url = self._git_https_url(source)
        destination_url = self._git_https_url(destination)
        source_ref = f"refs/heads/{source['default_branch']}"
        destination_ref = f"refs/heads/{destination['default_branch']}"
        with tempfile.TemporaryDirectory(prefix="manytask-sourcecraft-") as directory:
            checkout = Path(directory)
            self._git("check-ref-format", source_ref, cwd=checkout)
            self._git("check-ref-format", destination_ref, cwd=checkout)
            self._git("init", "--bare", cwd=checkout)
            self._git("fetch", "--no-tags", "--", source_url, f"{source_ref}:refs/heads/initial", cwd=checkout)
            self._git("push", "--", destination_url, f"refs/heads/initial:{destination_ref}", cwd=checkout)

    def _update_repo(
        self,
        repo_slug: str,
        data: dict[str, Any],
    ) -> None:
        response = self._request("PATCH", f"{self._org_slug}/{repo_slug}", json=data)
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException(f"Failed to update repo: {response.json()}")

    @retry(
        retry=retry_if_result(_is_transient),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=4),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        retry_error_callback=_return_last_response,
    )
    def _post_repo_role(self, repo_slug: str, payload: dict[str, Any]) -> httpx.Response:
        """POST /roles with retry on transient gateway/rate-limit errors."""
        reference = repo_slug if repo_slug.startswith("id:") else f"{self._org_slug}/{repo_slug}"
        return self._request("POST", f"repos/{reference}/roles", json=payload)

    def _add_repo_role(
        self,
        repo_slug: str,
        role: str,
        user_id: str,
    ) -> None:
        # POST /roles is idempotent on the SourceCraft side: re-posting a role
        # that already exists returns 200 OK. That means create_project can be
        # safely re-invoked to recover a partial setup (repo created, role
        # assignment failed on a previous run) without extra pre-flight checks.
        payload: dict[str, Any] = {
            "subject_roles": [
                {
                    "role": role,
                    "subject": {
                        "type": "user",
                        "id": user_id,
                    },
                }
            ]
        }
        response = self._post_repo_role(repo_slug, payload)
        if response.status_code != HTTPStatus.OK:
            data = response.json()
            if data.get("error_code", "") in {"FailedPrecondition", "UserNotOrganizationMember"}:
                logger.info(f"User {user_id} not found in org {self._org_slug}, inviting them")
                invitee_id = self._invite_user(user_id)
                payload["subject_roles"][0]["subject"] = {
                    "type": "invitee",
                    "id": invitee_id,
                }
                response = self._post_repo_role(repo_slug, payload)
                if response.status_code != HTTPStatus.OK:
                    raise RmsApiException(f"Failed to add repo role: {response.json()}")
            else:
                raise RmsApiException(f"Failed to add repo role: {response.json()}")

    def _pending_invites(self, user_id: str) -> list[str]:
        return [
            invite["subject"]["id"]
            for invite in self._list(f"orgs/{self._org_slug}/invites", "invites")
            if invite.get("status") in {"creating", "pending"}
            and invite.get("invitee", {}).get("id") == user_id
            and invite.get("subject", {}).get("type") == "invitee"
        ]

    def _invite_user(self, user_id: str) -> str:
        pending = self._pending_invites(user_id)
        if pending:
            return pending[0]
        user = self.get_rms_user_by_id(user_id)
        if user.id != user_id:
            raise RmsApiException("The SourceCraft invitation identity could not be verified")
        response = self._request("POST", f"orgs/{self._org_slug}/invites", json={"invitees": [{"slug": user.username}]})
        if response.status_code != HTTPStatus.ACCEPTED:
            raise RmsApiException(f"Failed to invite SourceCraft user (HTTP {response.status_code})")
        data = response.json()
        for _attempt in range(10):
            if data.get("status") == "success":
                for invite in data["response"].get("invites", []):
                    if invite.get("invitee", {}).get("id") == user_id:
                        return str(invite["subject"]["id"])
                break
            if data.get("status") not in {"scheduled", "in_progress"} or not data.get("operation_id"):
                break
            time.sleep(0.5)
            operation_id = quote(data["operation_id"], safe="")
            response = self._request("GET", f"operations/create-invites/id:{operation_id}")
            if response.status_code != HTTPStatus.OK:
                break
            data = response.json()
        raise RmsApiException("The SourceCraft invitation did not complete for this user")

    def student_repository_for_role(
        self, user: RmsUser, students_group: str, expected_id: str | None
    ) -> tuple[str, str]:
        slug = f"{students_group}-{normalize_string(user.username)}"
        response = self._get_repo(slug)
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException("Could not verify the student's SourceCraft repository")
        repo = response.json()
        repository_id = repo.get("id")
        if (
            not isinstance(repository_id, str)
            or not repository_id
            or repo.get("slug") != slug
            or repo.get("organization", {}).get("slug") != self._org_slug
            or repo.get("visibility") != "private"
            or expected_id is not None
            and repository_id != expected_id
        ):
            raise RmsApiException("The SourceCraft student repository identity changed")
        if (
            expected_id is None
            and repo.get("description") != f"Manytask student repository for {user.id}"
            and not self.check_user_has_repo_access(user.id, user.username, students_group)
        ):
            raise RmsApiException("The SourceCraft repository assignment could not be verified")
        return repository_id, slug

    def change_student_repository_role(self, repository_id: str, user_id: str, *, revoke: bool) -> None:
        identifier = quote(repository_id, safe="")
        if not revoke:
            self._add_repo_role(f"id:{identifier}", "developer", user_id)
            return
        pending = set(self._pending_invites(user_id))
        path = f"repos/id:{identifier}/roles"
        remove = []
        for binding in self._list(path, "subject_roles"):
            subject = binding.get("subject", {})
            kind, subject_id = subject.get("type"), subject.get("id")
            if binding.get("role") != "developer":
                continue
            if kind == "user" and subject_id == user_id or kind == "invitee" and subject_id in pending:
                remove.append(binding)
        if remove:
            response = self._request("POST", f"{path}/remove", json={"subject_roles": remove})
            if response.status_code != HTTPStatus.OK:
                raise RmsApiException(f"Could not revoke the SourceCraft repository role (HTTP {response.status_code})")

    def create_public_repo(
        self,
        course_group: str,
        course_public_repo: str,
    ) -> None:
        """Create a public repository for course materials.

        :param course_group: UNUSED
        :param course_public_repo: public repo slug
        """
        logger.info(f"Creating public repo: {course_public_repo}")

        self._create_repo(
            repo_slug=course_public_repo,
            visibility="public",
            create_readme=True,
        )

        self._update_repo(course_public_repo, {"template_type": "organizational"})

    def create_private_repo(
        self,
        course_group: str,
        repo_path: str,
        public_repo: str,
        students_group: str,
        course_name: str,
        template_language: str | None = None,
        *,
        provisioning_id: str | None = None,
    ) -> None:
        if (
            not provisioning_id
            or template_language is not None
            or not repo_path.startswith(f"{course_group}-")
            or repo_path in {public_repo, students_group}
            or repo_path.startswith(f"{students_group}-")
            or normalize_string(repo_path) != repo_path
        ):
            raise RmsApiException("SourceCraft requires a dedicated private repository slug under the course prefix")
        marker = f"Manytask course creation {provisioning_id}"
        repository, _ = self._create_repo(repo_path, "private", create_readme=True, description=marker)
        if repository.get("visibility") != "private" or repository.get("description") != marker:
            raise RmsApiException("The private repository slug is already in use by another resource")

    def verify_private_course_repository(
        self, repository_address: str, course_group: str, parent_group_id: int | None, rms_user_id: str
    ) -> CourseRepository:
        organization_id = self.create_course_group(parent_group_id, course_group, course_group)
        address = urlsplit(repository_address)
        if address.scheme or address.netloc:
            base = urlsplit(self._base_url)
            if (address.scheme, address.netloc) != (base.scheme, base.netloc):
                raise RmsApiException("Use a repository URL from the configured SourceCraft instance")
        if address.query or address.fragment:
            raise RmsApiException("Use a SourceCraft repository URL without a ref or query")
        path = address.path.strip("/").removeprefix(f"{self._org_slug}/").removesuffix(".git")
        if not path.startswith(f"{course_group}-") or normalize_string(path) != path:
            raise RmsApiException("The private repository must belong to the selected SourceCraft course prefix")
        response = self._get_repo(path)
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException("Could not verify the SourceCraft private repository")
        repo = response.json()
        if repo.get("visibility") != "private" or repo.get("organization", {}).get("id") != str(organization_id):
            raise RmsApiException("The repository must be private and in the configured SourceCraft organization")
        repository = self.course_repository(path, repo["id"])
        roles = self._list(f"repos/id:{quote(repository.id, safe='')}/roles", "subject_roles")
        if not any(
            row.get("subject") == {"type": "user", "id": rms_user_id} and row.get("role") in {"maintainer", "admin"}
            for row in roles
        ):
            raise RmsApiException("The teacher must have a direct maintainer or admin role in the private repository")
        return repository

    def course_repository(self, path: str, resource_id: str, *, provisioning_id: str | None = None) -> CourseRepository:
        canonical_path = f"{self._org_slug}/{path}"
        return CourseRepository(resource_id, canonical_path, f"{self._base_url}/{canonical_path}", provisioning_id)

    def delete_owned_course_repository(self, repository: CourseRepository) -> None:
        if repository.provisioning_id is None:
            raise RmsApiException("The private repository is linked to the course without being owned by Manytask")
        identifier = quote(repository.id, safe="")
        response = self._request("GET", f"repos/id:{identifier}")
        if response.status_code == HTTPStatus.NOT_FOUND:
            return
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException("Could not verify the private SourceCraft repository")
        repo = response.json()
        if (
            repo.get("id") != repository.id
            or repo.get("visibility") != "private"
            or repo.get("organization", {}).get("slug") != self._org_slug
            or f"{self._org_slug}/{repo.get('slug')}" != repository.path
            or repo.get("description") != f"Manytask course creation {repository.provisioning_id}"
        ):
            raise RmsApiException("Manytask cannot prove that the private repository belongs to this course")
        response = self._request("DELETE", f"repos/id:{identifier}")
        if response.status_code not in {HTTPStatus.NO_CONTENT, HTTPStatus.NOT_FOUND}:
            raise RmsApiException(f"Failed to remove owned SourceCraft repository (HTTP {response.status_code})")

    def provisioning_resource_id(self, path: str, *, is_group: bool) -> str | None:
        if is_group:
            return str(self._organization_id())
        response = self._get_repo(path)
        if response.status_code == HTTPStatus.NOT_FOUND:
            return None
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException("Could not verify a SourceCraft provisioning resource")
        identifier = response.json().get("id")
        return identifier if isinstance(identifier, str) and identifier else None

    def create_students_group(self, course_students_group: str, parent_group_id: int | None = None) -> None:
        # Student repositories use a slug prefix in the already verified organization.
        self.create_course_group(parent_group_id, course_students_group, course_students_group)

    def configure_course_manytask_token(
        self,
        public_repo: str,
        students_group: str,
        token: str,
        private_repo: str | None = None,
        *,
        resume: bool = False,
    ) -> None:
        if private_repo is None:
            return
        if private_repo.startswith("id:"):
            repository_id = quote(private_repo.removeprefix("id:"), safe="")
            response = self._request("GET", f"repos/id:{repository_id}")
        else:
            response = self._get_repo(private_repo)
        if response.status_code != HTTPStatus.OK or response.json().get("visibility") != "private":
            raise RmsApiException("The SourceCraft grading secret requires a verified private repository")
        repository = response.json()
        if repository.get("organization", {}).get("id") != str(self._organization_id()):
            raise RmsApiException("The private grading repository belongs to another organization")
        repository_id = quote(repository["id"], safe="")
        encoded = base64.b64encode(token.encode()).decode()
        response = self._request("PUT", f"repos/id:{repository_id}/secrets/MANYTASK_TOKEN", json={"value": encoded})
        if response.status_code != HTTPStatus.ACCEPTED:
            raise RmsApiException(
                f"Could not configure the private SourceCraft grading secret (HTTP {response.status_code})"
            )
        operation = response.json()
        for _attempt in range(10):
            if operation.get("status") == "success":
                return
            if operation.get("status") not in {"scheduled", "in_progress"} or not operation.get("operation_id"):
                break
            time.sleep(0.5)
            operation_id = quote(operation["operation_id"], safe="")
            response = self._request("GET", f"operations/secrets/id:{operation_id}")
            if response.status_code != HTTPStatus.OK:
                break
            operation = response.json()
        raise RmsApiException("The SourceCraft grading secret setup did not complete")

    def resolve_submission_repository(self, course: Course, repository_id: str, pusher_id: str) -> str:
        identifier = quote(repository_id, safe="")
        response = self._request("GET", f"repos/id:{identifier}")
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException("The SourceCraft submission repository could not be verified")
        repo = response.json()
        user = self.get_rms_user_by_id(pusher_id)
        slug = f"{course.gitlab_course_students_group}-{normalize_string(user.username)}"
        if (
            user.id != pusher_id
            or repo.get("id") != repository_id
            or repo.get("organization", {}).get("slug") != self._org_slug
            or repo.get("visibility") != "private"
            or repo.get("slug") != slug
            or not self.check_user_has_repo_access(user.id, user.username, course.gitlab_course_students_group)
        ):
            raise RmsApiException("The SourceCraft repository is outside the pusher's course enrollment")
        return f"https://git.sourcecraft.dev/{quote(self._org_slug, safe='')}/{quote(slug, safe='')}.git"

    def verify_grading_run(self, repo_id: str, run_slug: str) -> str:
        identifier = quote(repo_id, safe="")
        response = self._request("GET", f"repos/id:{identifier}")
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException("The private SourceCraft grading repository could not be verified")
        repo = response.json()
        if (
            repo.get("id") != repo_id
            or repo.get("organization", {}).get("slug") != self._org_slug
            or repo.get("visibility") != "private"
        ):
            raise RmsApiException("The grading repository must be private and in the configured organization")
        slug = quote(repo["slug"], safe="")
        response = self._request("GET", f"repos/{self._org_slug}/{slug}/cicd/runs/{run_slug}")
        if response.status_code != HTTPStatus.OK or response.json().get("slug") != run_slug:
            raise RmsApiException("The SourceCraft grading run could not be verified")
        return f"{self._base_url.rstrip('/')}/{self._org_slug}/{slug}/cicd/runs/{run_slug}"

    def check_project_exists(
        self,
        project_name: str,
        project_group: str,
    ) -> bool:
        """Check if a project exists in the given group.

        :param project_name: repo slug suffix; MUST be the RMS-native username
            (``RmsUser.username``) rather than the auth-provider login, because
            :meth:`create_project` derives the slug from ``rms_user.username``
            and on SourceCraft the two may differ (e.g. fallback slug ``ps5-1``
            for a Yandex login ``Ps5`` when ``ps5`` is taken).
        :param project_group: repo slug prefix
        :return: True if repo exists, False otherwise
        """
        response = self._get_repo(f"{project_group}-{normalize_string(project_name)}")

        if response.status_code == HTTPStatus.OK:
            return True
        elif response.status_code == HTTPStatus.NOT_FOUND:
            logger.info(f"Project {project_group}-{project_name} not found")
            return False
        else:
            raise RmsApiException(f"Failed to check if project exists: {response.json()}")

    def check_user_has_repo_access(
        self,
        rms_user_id: str,
        project_name: str,
        project_group: str,
    ) -> bool:
        """Return True if the user is an active member (accepted invitation) of their repo."""
        repo_slug = f"{project_group}-{normalize_string(project_name)}"
        response = self._request("GET", f"repos/{self._org_slug}/{repo_slug}/roles")
        if response.status_code != HTTPStatus.OK:
            return False  # don't block on API errors
        for entry in response.json().get("subject_roles", []):
            subject = entry.get("subject", {})
            if subject.get("id") == rms_user_id and subject.get("type") == "user":
                return True
        return False

    def _list(self, path: str, collection: str) -> Iterator[dict[str, Any]]:
        params: dict[str, str] = {}
        seen_tokens: set[str] = set()
        while True:
            response = self._request("GET", path, params=params)
            if response.status_code != HTTPStatus.OK:
                raise RmsApiException(f"Failed to list SourceCraft {collection} (HTTP {response.status_code})")
            page = response.json()
            yield from page.get(collection, [])
            token = page.get("next_page_token")
            if not token:
                return
            if token in seen_tokens:
                raise RmsApiException(f"SourceCraft repeated a page token while listing {collection}")
            seen_tokens.add(token)
            params = {"page_token": token}

    def list_group_projects(self, group_path: str) -> list[str]:
        if not group_path or normalize_string(group_path) != group_path:
            raise RmsApiException("SourceCraft course repository prefix must be a non-empty normalized slug")
        organization_id = self._organization_id()
        return [
            f"{self._org_slug}/{repository['slug']}"
            for repository in self._list(f"orgs/id:{organization_id}/repos", "repositories")
            if repository["slug"].startswith(f"{group_path}-")
        ]

    def ensure_project_settings(
        self,
        project: Any,
        ci_config_path: str,
        protected_branches: list[ProtectedBranchSettings],
    ) -> bool:
        raise RmsApiException(
            "SourceCraft branch protection is managed in .sourcecraft/branches.yaml or the organization policy"
        )

    def create_project(
        self,
        rms_user: RmsUser,
        course_students_group: str,
        course_public_repo: str,
        ci_config_path: str,
        protected_branches: list[ProtectedBranchSettings],
    ) -> None:
        """Create a personal repo for a student.

        :param rms_user: User information
        :param course_students_group: repo slug prefix
        :param course_public_repo: public repo slug
        :param ci_config_path: UNUSED, SourceCraft has no way to override the CI config path
        :param protected_branches: UNUSED here, SourceCraft branch protection is declared in
            .sourcecraft/branches.yaml inside the repository (so it comes with the template repo), not via the API
        """
        logger.info(f"Creating repo for user {rms_user.username}")

        student_repo_slug = f"{course_students_group}-{normalize_string(rms_user.username)}"

        response = self._get_repo(course_public_repo)
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException(f"Failed to get public course repository (HTTP {response.status_code})")
        source = response.json()
        marker = f"Manytask student repository for {rms_user.id}"
        repository, created = self._create_repo(
            repo_slug=student_repo_slug,
            visibility="private",
            default_branch=source["default_branch"],
            description=marker,
        )
        if not created and (
            repository.get("visibility") != "private"
            or repository.get("description") != marker
            and not self.check_user_has_repo_access(rms_user.id, rms_user.username, course_students_group)
        ):
            raise RmsApiException("The existing SourceCraft repository could not be verified for this student")
        if created or repository.get("is_empty") is True:
            self._copy_history(source, repository)

        self._add_repo_role(student_repo_slug, "developer", rms_user.id)

    def get_url_for_task_base(self, course_public_repo: str, default_branch: str) -> str:
        """Get URL for task base directory in the public repository.

        :param course_public_repo: public repo slug
        :param default_branch: default branch name
        :return: URL to the task base directory
        """
        return f"{self._base_url}/{self._org_slug}/{course_public_repo}?ref={default_branch}"

    def get_url_for_repo(
        self,
        username: str,
        course_students_group: str,
    ) -> str:
        """Get URL for a student's repository.

        :param username: student's username
        :param course_students_group: repo slug prefix
        :return: URL to the student's repository
        """
        return f"{self._base_url}/{self._org_slug}/{course_students_group}-{normalize_string(username)}"

    def get_url_for_piplines(
        self,
        username: str,
        course_students_group: str,
    ) -> str:
        return f"{self.get_url_for_repo(username, course_students_group)}/cicd/runs"

    def register_new_user(
        self,
        username: str,
        firstname: str,
        lastname: str,
        email: str,
        password: str,
    ) -> RmsUser:
        raise NotImplementedError("register_new_user method not implemented yet")

    def get_rms_user_by_id(
        self,
        user_id: str,
    ) -> RmsUser:
        return self._get_user_profile(f"id:{user_id}")

    def get_rms_user_by_username(
        self,
        username: str,
    ) -> RmsUser:
        try:
            return self._get_user_by_yandex_login(username)
        except RmsApiException:
            user_slug = normalize_string(username)
            logger.info(f"No yandex login {username}, looking up the user in SourceCraft by slug {user_slug}")
            return self._get_user_profile(user_slug)

    def get_rms_user_for_auth_login(self, username: str) -> RmsUser:
        # A matching SourceCraft slug does not establish ownership of a Yandex account.
        return self._get_user_by_yandex_login(username)

    def _get_user_by_yandex_login(self, auth_username: str) -> RmsUser:
        cloud_id = self._get_cloud_id_by_yandex_login(auth_username)
        return self._get_user_profile(f"cloud-id:{cloud_id}")

    def _get_cloud_id_by_yandex_login(self, yandex_login: str) -> str:
        client = self._sdk.client(YandexPassportUserAccountServiceStub)
        try:
            response = client.GetByLogin(GetUserAccountByLoginRequest(login=yandex_login))
        except grpc.RpcError as e:
            raise RmsApiException(f"Failed to get cloud id by yandex login: {e}") from e
        return response.id

    def _get_user_profile(self, identity: str) -> RmsUser:
        response = self._request("GET", f"users/{identity}")
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException(f"Failed to get user profile by identity {identity}: {response.json()}")
        return self._unmarshal_user_profile(response.json())

    def _unmarshal_user_profile(self, data: dict[str, Any]) -> RmsUser:
        return RmsUser(
            id=data["id"],
            username=data["username"],
            name=data["display_name"],
        )

    def _organization_id(self) -> int:
        response = self._request("GET", f"orgs/{self._org_slug}")
        if response.status_code != HTTPStatus.OK:
            raise RmsApiException(f"Cannot verify configured SourceCraft organization (HTTP {response.status_code})")
        organization = response.json()
        identifier = organization.get("id")
        if (
            organization.get("slug") != self._org_slug
            or not isinstance(identifier, str)
            or not identifier.isascii()
            or not identifier.isdecimal()
            or not 0 < int(identifier) < 2**63
        ):
            raise RmsApiException("SourceCraft organization returned an unrecognized identifier")
        return int(identifier)

    def create_namespace_group(self, name: str, path: str, description: str | None = None) -> int:
        """Attach the namespace to the configured existing organization."""
        return self._organization_id()

    def add_user_to_namespace_group(
        self,
        gitlab_group_id: int,
        rms_id: str,
    ) -> None:
        # Manytask namespace roles do not confer organization-wide administrator privileges.
        self.create_course_group(gitlab_group_id, "", "")

    def remove_user_from_namespace_group(
        self,
        gitlab_group_id: int,
        rms_id: str,
    ) -> None:
        self.create_course_group(gitlab_group_id, "", "")

    def create_course_group(self, parent_group_id: int | None, course_name: str, course_slug: str) -> int:
        """Verify the organization's identity for this course's repository slug prefix."""
        organization_id = self._organization_id()
        if parent_group_id not in {None, -1, organization_id}:
            raise RmsApiException("The course namespace refers to a different SourceCraft organization")
        return organization_id

    def delete_group(self, group_id: int) -> None:
        raise RmsApiException("SourceCraft courses share the configured organization, which Manytask cannot delete")

    def delete_project(self, project_id: int) -> None:
        raise RmsApiException("SourceCraft repository deletion requires a verified Manytask course binding")

    def get_group_path_by_id(self, group_id: int) -> str | None:
        return self._org_slug if group_id in {-1, self._organization_id()} else None
