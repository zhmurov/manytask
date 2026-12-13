"""Sign-in, enrollment, recovery and inherited access through HTTP routes."""

from http import HTTPStatus
from typing import Any
from unittest.mock import patch

import gitlab
import pytest
from authlib.integrations.base_client import OAuthError
from bs4 import BeautifulSoup
from flask import Flask, url_for
from flask.testing import FlaskClient
from flask_wtf import CSRFProtect
from sqlalchemy.exc import NoResultFound

from manytask.abstract import (
    AuthenticatedUser,
    RmsApiException,
)
from manytask.course import CourseStatus
from manytask.database import UserIdentityConflictError
from manytask.mock_auth import MockAuthApi
from tests import web_fixtures
from tests.constants import (
    TEST_COURSE_NAME,
    TEST_EMAIL,
    TEST_FIRST_NAME,
    TEST_FIRST_NAME_1,
    TEST_GITLAB_SESSION_VERSION,
    TEST_LAST_NAME,
    TEST_LAST_NAME_1,
    TEST_PASSWORD,
    TEST_RMS_ID,
    TEST_STUDENTS_GROUP,
    TEST_TOKEN,
    TEST_USER_ID,
    TEST_USERNAME,
    TEST_USERNAME_1,
)
from tests.helpers import (
    MockCourseBase,
    build_test_session,
    set_session,
)

app = web_fixtures.app
mock_course = web_fixtures.mock_course
mock_storage_api = web_fixtures.mock_storage_api
setup_environment = web_fixtures.setup_environment


@pytest.mark.parametrize("page", ["", "database", "create_project"])
def test_enrolled_user_with_missing_repository_sees_recovery(app, mock_gitlab_oauth, page):
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    app.rms_api.projects.pop(f"{TEST_STUDENTS_GROUP}/{TEST_USERNAME}")

    with app.test_client() as client:
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(f"/{TEST_COURSE_NAME}/{page}")
        assert response.status_code == HTTPStatus.FOUND
        assert response.location == f"/{TEST_COURSE_NAME}/recover_project"

        recovery = client.get(response.location)
        assert recovery.status_code == HTTPStatus.OK
        assert b"Your course repository has been lost or deleted" in recovery.data
        soup = BeautifulSoup(recovery.data, "html.parser")
        form = soup.find("form", action=f"/{TEST_COURSE_NAME}/recover_project")
        assert form.find("button", type="submit").get_text(strip=True) == "Re-create repository"
        assert form.find("input", {"name": "csrf_token"}) is not None


def test_recovery_recreates_repository_from_current_public_repo(app, mock_course, mock_gitlab_oauth):
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    app.rms_api.projects.pop(f"{TEST_STUDENTS_GROUP}/{TEST_USERNAME}")
    mock_course.gitlab_course_public_repo = "course/current-public"

    with app.test_client() as client:
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(f"/{TEST_COURSE_NAME}/recover_project")
        csrf_token = BeautifulSoup(response.data, "html.parser").find("input", {"name": "csrf_token"})["value"]

        with (
            patch.object(app.rms_api, "create_project", wraps=app.rms_api.create_project) as create_repo,
            patch.object(app.storage_api, "sync_user_on_course") as sync_membership,
        ):
            response = client.post(f"/{TEST_COURSE_NAME}/recover_project", data={"csrf_token": csrf_token})

        assert response.status_code == HTTPStatus.FOUND
        assert response.location == f"/{TEST_COURSE_NAME}/"
        create_repo.assert_called_once()
        rms_user, students_group, public_repo, ci_config_path, protected_branches = create_repo.call_args.args
        assert rms_user.username == TEST_USERNAME
        assert students_group == TEST_STUDENTS_GROUP
        assert public_repo == "course/current-public"
        assert ci_config_path == mock_course.ci_config_path
        assert protected_branches == mock_course.protected_branches
        sync_membership.assert_not_called()
        assert app.rms_api.check_project_exists(TEST_USERNAME, TEST_STUDENTS_GROUP)
        assert client.get(f"/{TEST_COURSE_NAME}/").status_code == HTTPStatus.OK


def test_recovery_requires_existing_enrollment(app, mock_gitlab_oauth):
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    with (
        app.test_client() as client,
        patch.object(app.storage_api, "check_user_on_course", return_value=False),
        patch.object(app.rms_api, "create_project") as create_repo,
    ):
        set_session(client, build_test_session(include_manytask=True))
        enrollment = client.get(f"/{TEST_COURSE_NAME}/create_project")
        csrf_token = BeautifulSoup(enrollment.data, "html.parser").find("input", {"name": "csrf_token"})["value"]
        response = client.post(f"/{TEST_COURSE_NAME}/recover_project", data={"csrf_token": csrf_token})
        assert response.status_code == HTTPStatus.FORBIDDEN
        create_repo.assert_not_called()


def test_recovery_skips_creation_when_repository_has_returned(app, mock_gitlab_oauth):
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    with app.test_client() as client:
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(f"/{TEST_COURSE_NAME}/recover_project")
        assert response.status_code == HTTPStatus.FOUND
        assert response.location == f"/{TEST_COURSE_NAME}/"


def test_recovery_shows_rms_error_without_leaking_backend_details(app, mock_gitlab_oauth):
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    app.rms_api.projects.pop(f"{TEST_STUDENTS_GROUP}/{TEST_USERNAME}")

    with (
        app.test_client() as client,
        patch.object(app.rms_api, "create_project", side_effect=RmsApiException("ResourceExhausted")),
    ):
        set_session(client, build_test_session(include_manytask=True))
        recovery = client.get(f"/{TEST_COURSE_NAME}/recover_project")
        csrf_token = BeautifulSoup(recovery.data, "html.parser").find("input", {"name": "csrf_token"})["value"]

        response = client.post(f"/{TEST_COURSE_NAME}/recover_project", data={"csrf_token": csrf_token})
        assert response.status_code == HTTPStatus.OK
        assert b"course staff" in response.data
        assert b"ResourceExhausted" not in response.data
        assert not app.rms_api.check_project_exists(TEST_USERNAME, TEST_STUDENTS_GROUP)


def test_signup_get(app):
    CSRFProtect(app)
    with app.test_request_context():
        response = app.test_client().get("/signup")
        assert response.status_code == HTTPStatus.OK


def test_signup_get_disabled_redirects_to_login(app):
    CSRFProtect(app)
    app.app_config.disable_signup = True
    with app.test_request_context():
        response = app.test_client().get("/signup")
        assert response.status_code == HTTPStatus.FOUND
        assert response.location == url_for("root.login")


def test_signup_post_password_mismatch(app, mock_course):
    CSRFProtect(app)
    with app.test_client() as client:
        response = client.get("/signup")
        soup = BeautifulSoup(response.data, "html.parser")
        csrf_token = soup.find("input", {"name": "csrf_token"})["value"]

        response = client.post(
            "/signup",
            data={
                "csrf_token": csrf_token,
                "username": TEST_USERNAME,
                "firstname": "Test",
                "lastname": "User",
                "email": "test@example.com",
                "password": "password123",
                "password2": "password456",
                "secret": mock_course.registration_secret,
            },
        )
        assert response.status_code == HTTPStatus.OK
        assert b"Passwords don&#39;t match" in response.data


def test_logout(app):
    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess["auth"] = {"version": TEST_GITLAB_SESSION_VERSION, "username": TEST_USERNAME}
            response = client.get("/logout")
            assert response.status_code == HTTPStatus.FOUND
            assert response.headers["Location"] == "/"
            with client.session_transaction() as sess:
                assert "auth" not in sess


def test_index_renders_namespace_table_for_namespace_admin(app, mock_gitlab_oauth):
    CSRFProtect(app)
    namespace = MockCourseBase()
    namespace.id = 1
    namespace.name = "Test namespace"
    namespace.slug = "test-namespace"
    namespace.description = "Namespace description"
    namespace.gitlab_group_id = 1

    app.storage_api.get_namespace_admin_namespaces = lambda _username: [namespace.id]
    app.storage_api.get_user_namespaces = lambda _username: [(namespace, "namespace_admin")]
    app.storage_api.get_namespace_users = lambda _namespace_id: [1, 2]
    app.storage_api.get_namespace_courses = lambda _namespace_id: [{"name": "course"}]

    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth

            response = client.get("/")

    assert response.status_code == HTTPStatus.OK
    body = response.data.decode()
    assert "Namespaces you administer" in body
    assert 'id="admin-namespaces-table"' in body
    assert "adminNamespacesData" in body
    assert 'title: "Edit"' in body
    assert "Test namespace" in body
    assert "/instance_admin/namespaces/1" in body
    assert "createNamespaceModal" not in body
    assert "create-namespace.js" not in body


@pytest.mark.parametrize("description", [None, "Namespace <description>\nMore details"])
def test_namespace_admin_can_access_namespace_panel(
    app: Flask, mock_gitlab_oauth: Any, description: str | None
) -> None:
    """Namespace admins can open the panel where they manage their namespace."""
    namespace = MockCourseBase()
    namespace.id = 1
    namespace.name = "Test namespace"
    namespace.slug = "test-namespace"
    namespace.description = description
    namespace.gitlab_group_id = 1

    app.storage_api.get_namespace_by_id = lambda _namespace_id, _username: (namespace, "namespace_admin")
    app.storage_api.get_namespace_users = lambda _namespace_id: []
    app.storage_api.get_namespace_courses = lambda _namespace_id: []
    app.storage_api.get_all_users = lambda: []

    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth

            response = client.get(f"/instance_admin/namespaces/{namespace.id}")

    assert response.status_code == HTTPStatus.OK
    soup = BeautifulSoup(response.data, "html.parser")
    form = soup.find("form", id="namespaceSettingsForm")
    assert form is not None
    assert form["data-update-url"] == f"/api/namespaces/{namespace.id}"
    name_input = form.find("input", id="namespaceName", attrs={"name": "name"})
    assert name_input is not None
    assert name_input["value"] == namespace.name
    assert name_input.has_attr("required")
    description_input = form.find("textarea", id="namespaceDescription", attrs={"name": "description"})
    assert description_input is not None
    assert description_input.get_text() == (description or "")
    submit = form.find("button", attrs={"type": "submit"})
    assert submit is not None
    assert submit.get_text(strip=True) == "Save Changes"
    assert form.find("button", attrs={"data-bs-target": "#deleteNamespaceModal"}) is not None
    delete_form = soup.find("form", id="deleteNamespaceForm")
    assert delete_form is not None
    assert delete_form["data-delete-url"] == f"/api/namespaces/{namespace.id}"
    assert delete_form["data-redirect-url"] == "/"
    assert delete_form.find("input", id="deleteNamespaceName").has_attr("required")
    assert delete_form.find("button", attrs={"type": "submit"}).has_attr("disabled")
    assert soup.find(id="deleteNamespaceExpectedName").get_text() == namespace.name
    assert soup.find(id="deleteNamespaceError")["role"] == "alert"
    assert "namespace-delete.js" in response.text


def test_namespace_admin_cannot_access_another_namespace_panel(app, mock_gitlab_oauth):
    """Namespace admin access is limited to the requested namespace."""
    app.storage_api.get_namespace_by_id = lambda namespace_id, _username: (
        MockCourseBase(),
        "namespace_admin" if namespace_id == 1 else "program_manager",
    )

    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth

            response = client.get("/instance_admin/namespaces/2")

    assert response.status_code == HTTPStatus.FORBIDDEN


def test_signup_post_success(app, mock_gitlab_oauth, mock_storage_api, mock_course):
    CSRFProtect(app)
    data = {
        "username": TEST_USERNAME_1,
        "firstname": TEST_FIRST_NAME_1,
        "lastname": TEST_LAST_NAME_1,
        "email": "test@example.com",
        "password": "password",
        "password2": "password",
    }

    with (
        patch.object(mock_gitlab_oauth.auth_provider, "authorize_access_token") as mock_authorize_access_token,
        patch.object(mock_storage_api, "update_or_create_user") as mock_register_new_mt_user,
        patch.object(mock_storage_api, "get_stored_user_by_username", side_effect=NoResultFound),
        # app.test_request_context(),
    ):
        app.oauth = mock_gitlab_oauth
        mock_authorize_access_token.return_value = {
            "access_token": "test_token",
            "refresh_token": "test_token",
        }
        with app.test_client() as client:
            response = client.get("/signup")
            soup = BeautifulSoup(response.data, "html.parser")
            csrf_token = soup.find("input", {"name": "csrf_token"})["value"]
            data["csrf_token"] = csrf_token
            response = client.post(url_for("root.signup", course_name=TEST_COURSE_NAME), data=data)
            assert response.status_code == HTTPStatus.FOUND
            assert response.location == url_for("root.login")

            rms_user = app.rms_api.get_rms_user_by_username(TEST_USERNAME_1)

            mock_register_new_mt_user.assert_called_once_with(
                username=TEST_USERNAME_1,
                first_name=TEST_FIRST_NAME_1,
                last_name=TEST_LAST_NAME_1,
                rms_id=rms_user.id,
                auth_id=int(rms_user.id),
            )


def _signup_form_data(client: FlaskClient, username: str) -> dict[str, str]:
    response = client.get("/signup")
    csrf_token = BeautifulSoup(response.data, "html.parser").find("input", {"name": "csrf_token"})["value"]
    return {
        "csrf_token": csrf_token,
        "username": username,
        "firstname": TEST_FIRST_NAME,
        "lastname": TEST_LAST_NAME,
        "email": TEST_EMAIL,
        "password": TEST_PASSWORD,
        "password2": TEST_PASSWORD,
    }


def test_signup_rejects_missing_gitlab_account_for_existing_manytask_username(app):
    CSRFProtect(app)
    with (
        app.test_client() as client,
        patch.object(app.rms_api, "get_rms_user_by_username", side_effect=RmsApiException("User not found")),
        patch.object(app.rms_api, "register_new_user") as register_new_user,
        patch.object(app.storage_api, "update_or_create_user") as update_or_create_user,
    ):
        response = client.post("/signup", data=_signup_form_data(client, TEST_USERNAME))

    assert response.status_code == HTTPStatus.OK
    assert b"The GitLab account for this Manytask username is missing." in response.data
    assert b"Please contact Manytask support." in response.data
    register_new_user.assert_not_called()
    update_or_create_user.assert_not_called()


def test_signup_rejects_existing_username_with_gitlab_account(app):
    CSRFProtect(app)
    with (
        app.test_client() as client,
        patch.object(app.rms_api, "register_new_user") as register_new_user,
    ):
        response = client.post("/signup", data=_signup_form_data(client, TEST_USERNAME))

    assert response.status_code == HTTPStatus.OK
    assert b"This username is already registered. Please log in." in response.data
    register_new_user.assert_not_called()


def test_signup_allows_unbound_initial_admin(app):
    CSRFProtect(app)
    admin = app.storage_api.stored_user
    admin.username = TEST_USERNAME_1
    admin.instance_admin = True
    admin.rms_id = "-1"
    admin.auth_id = -1

    with (
        app.test_client() as client,
        patch.object(app.storage_api, "update_or_create_user") as update_or_create_user,
    ):
        response = client.post("/signup", data=_signup_form_data(client, TEST_USERNAME_1))

    assert response.status_code == HTTPStatus.FOUND
    assert response.location == "/login"
    update_or_create_user.assert_called_once()


def test_signup_shows_support_message_if_username_is_claimed_during_registration(app):
    CSRFProtect(app)
    with (
        app.test_client() as client,
        patch.object(app.storage_api, "get_stored_user_by_username", side_effect=NoResultFound),
        patch.object(app.storage_api, "update_or_create_user", side_effect=UserIdentityConflictError("conflict")),
    ):
        response = client.post("/signup", data=_signup_form_data(client, TEST_USERNAME_1))

    assert response.status_code == HTTPStatus.OK
    assert b"The GitLab account for this Manytask username is missing." in response.data
    assert b"Please contact Manytask support." in response.data


def test_login_get_redirect_to_gitlab(app, mock_gitlab_oauth):
    with app.test_request_context():
        app.oauth = mock_gitlab_oauth

        with (
            patch.object(mock_gitlab_oauth.auth_provider, "authorize_redirect") as mock_authorize_redirect,
            app.test_request_context(),
        ):
            app.test_client().get(url_for("root.login"))
            mock_authorize_redirect.assert_called_once()
            args, _ = mock_authorize_redirect.call_args
            assert args[0] == url_for("root.login_finish", _external=True)


def test_login_finish_get_with_code(app, mock_gitlab_oauth):
    with (
        patch.object(app.auth_api, "get_authenticated_user") as mock_get_authenticated_user,
        patch.object(mock_gitlab_oauth.auth_provider, "authorize_access_token") as mock_authorize_access_token,
        app.test_request_context(),
    ):
        app.oauth = mock_gitlab_oauth

        mock_get_authenticated_user.return_value = AuthenticatedUser(id=TEST_USER_ID, username=TEST_USERNAME)
        mock_authorize_access_token.return_value = {
            "access_token": "test_token",
            "refresh_token": "test_token",
        }

        response = app.test_client().get(url_for("root.login_finish"), query_string={"code": "test_code"})

        assert response.status_code == HTTPStatus.FOUND
        assert response.location == url_for("root.signup_finish")

        mock_authorize_access_token.assert_called_once()

        mock_get_authenticated_user.assert_called_once()
        args, _ = mock_get_authenticated_user.call_args
        assert args[0] == "test_token"


def test_login_oauth_error(app, mock_gitlab_oauth):
    with (
        patch.object(mock_gitlab_oauth.auth_provider, "authorize_access_token", side_effect=OAuthError("OAuth error")),
        app.test_request_context(),
    ):
        app.oauth = mock_gitlab_oauth
        with app.test_client() as client:
            response = client.get(url_for("root.login_finish"), query_string={"code": "test_code"})
            with client.session_transaction() as auth_session:
                assert "auth" not in auth_session
        assert response.status_code == HTTPStatus.FOUND
        assert response.location == url_for("root.index")


def test_signup_finish_with_valid_session(app, mock_gitlab_oauth):
    with app.test_request_context():
        with (
            app.test_client() as client,
            patch.object(app.storage_api, "get_stored_user_by_auth_id") as mock_get_stored_user_by_auth_id,
        ):
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth
            response = client.post(url_for("root.signup_finish"))
            assert response.status_code == HTTPStatus.FOUND
            assert response.location == url_for("root.index")
            mock_get_stored_user_by_auth_id.assert_not_called()


def test_signup_finish_with_existing_user_in_db(app, mock_gitlab_oauth):
    with app.test_request_context():
        with (
            app.test_client() as client,
        ):
            set_session(client, build_test_session(include_rms=False))
            app.oauth = mock_gitlab_oauth
            response = client.post(url_for("root.signup_finish"))
            assert response.status_code == HTTPStatus.FOUND
            assert response.location == url_for("root.index")

            with client.session_transaction() as sess:
                assert "version" in sess["rms"]
                assert sess["rms"]["username"] == TEST_USERNAME


def test_signup_finish_existing_user_uses_rms_username_not_auth_login(app, mock_gitlab_oauth):
    """Regression: on stale-session restoration, ``session['rms']['username']`` must be the
    RMS-native username (fetched from the RMS API by ``rms_id``), not the auth-provider login.

    On SourceCraft the two can differ (e.g. Yandex login ``Ps5`` vs SC username ``ps5-1`` when
    the natural slug is taken). Aliasing the auth login here poisons downstream slug lookups
    such as ``check_project_exists`` and eventually surfaces as a 500 ``SlugIsNotAvailable``
    from ``create_project``.
    """
    from manytask.abstract import RmsUser as _RmsUser
    from tests.constants import TEST_RMS_ID as _TEST_RMS_ID

    # Simulate SourceCraft assigning a fallback slug: auth login differs from RMS username.
    app.rms_api.users[_TEST_RMS_ID] = _RmsUser(id=_TEST_RMS_ID, username="ps5-1", name="Test User")

    with app.test_request_context():
        with app.test_client() as client:
            set_session(client, build_test_session(include_rms=False))
            app.oauth = mock_gitlab_oauth
            response = client.post(url_for("root.signup_finish"))
            assert response.status_code == HTTPStatus.FOUND

            with client.session_transaction() as sess:
                # RMS-native username was fetched from the API, not aliased from auth session.
                assert sess["rms"]["username"] == "ps5-1"
                assert sess["auth"]["username"] == TEST_USERNAME  # sanity: auth login unchanged


def test_signup_finish_rejects_different_gitlab_account_for_existing_username(app, mock_gitlab_oauth):
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    with (
        app.test_client() as client,
        patch.object(app.storage_api, "get_stored_user_by_auth_id", return_value=None),
        patch.object(app.storage_api, "update_or_create_user") as update_or_create_user,
    ):
        set_session(client, build_test_session(include_rms=False))
        response = client.get("/signup_finish")

    assert response.status_code == HTTPStatus.OK
    assert b"The GitLab account for this Manytask username is missing." in response.data
    assert b"Please contact Manytask support." in response.data
    update_or_create_user.assert_not_called()


def test_signup_finish_allows_unbound_initial_admin(app, mock_gitlab_oauth):
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    admin = app.storage_api.stored_user
    admin.instance_admin = True
    admin.rms_id = "-1"
    admin.auth_id = -1

    with (
        app.test_client() as client,
        patch.object(app.storage_api, "get_stored_user_by_auth_id", side_effect=[None, None, admin]),
        patch.object(app.storage_api, "update_or_create_user") as update_or_create_user,
    ):
        set_session(client, build_test_session(include_rms=False))
        response = client.get("/signup_finish")
        assert response.status_code == HTTPStatus.OK
        assert b"The GitLab account for this Manytask username is missing." not in response.data

        csrf_token = BeautifulSoup(response.data, "html.parser").find("input", {"name": "csrf_token"})["value"]
        response = client.post(
            "/signup_finish", data={"firstname": "Test", "lastname": "User", "csrf_token": csrf_token}
        )

    assert response.status_code == HTTPStatus.FOUND
    assert response.location == "/"
    update_or_create_user.assert_called_once_with(
        username=TEST_USERNAME,
        first_name="Test",
        last_name="User",
        rms_id=TEST_RMS_ID,
        auth_id=TEST_USER_ID,
    )


def test_signup_finish_with_new_user_in_db(app, mock_gitlab_oauth):
    CSRFProtect(app)
    data = {
        "firstname": "Test",
        "lastname": "User",
    }

    with app.test_request_context():
        with (
            app.test_client() as client,
            patch.object(app.storage_api, "get_stored_user_by_auth_id") as mock_get_stored_user_by_auth_id,
            patch.object(app.storage_api, "get_stored_user_by_username", side_effect=NoResultFound),
            patch.object(app.storage_api, "update_or_create_user") as mock_update_or_create_user,
        ):
            set_session(client, build_test_session(include_rms=False))
            app.oauth = mock_gitlab_oauth
            mock_get_stored_user_by_auth_id.side_effect = [None, None, app.storage_api.stored_user]

            response = client.get(url_for("root.signup_finish"))
            soup = BeautifulSoup(response.data, "html.parser")
            csrf_token = soup.find("input", {"name": "csrf_token"})["value"]
            data["csrf_token"] = csrf_token
            response = client.post(url_for("root.signup_finish"), data=data)
            assert response.status_code == HTTPStatus.FOUND
            assert response.location == url_for("root.index")

            with client.session_transaction() as sess:
                assert "version" in sess["rms"]
                assert sess["rms"]["username"] == TEST_USERNAME
                rms_id = sess["rms"]["rms_id"]

            mock_update_or_create_user.assert_called_once_with(
                username=TEST_USERNAME,
                first_name="Test",
                last_name="User",
                rms_id=rms_id,
                auth_id=TEST_USER_ID,
            )


@pytest.mark.parametrize("can_edit", [True, False])
@pytest.mark.parametrize("invalid_secret", [True, False])
def test_enrollment_edit_link_permissions(
    app: Flask, mock_gitlab_oauth: object, can_edit: bool, invalid_secret: bool
) -> None:
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    app.storage_api.course_admin = can_edit
    app.storage_api.get_course(TEST_COURSE_NAME).token = TEST_TOKEN
    with (
        app.test_client() as client,
        patch.object(app.storage_api, "check_user_on_course", return_value=False),
    ):
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(f"/{TEST_COURSE_NAME}/create_project")
        if invalid_secret:
            csrf_token = BeautifulSoup(response.data, "html.parser").find("input", {"name": "csrf_token"})["value"]
            response = client.post(
                f"/{TEST_COURSE_NAME}/create_project",
                data={"csrf_token": csrf_token, "secret": "invalid-secret"},
            )
            assert b"Invalid secret" in response.data

        assert response.status_code == HTTPStatus.OK
        soup = BeautifulSoup(response.data, "html.parser")
        edit_link = soup.find("a", href=f"/instance_admin/courses/{TEST_COURSE_NAME}/edit")
        assert (edit_link is not None) == can_edit
        if can_edit:
            assert edit_link.get_text(strip=True) == "Back to editing course"


@pytest.mark.parametrize("closed_status", [CourseStatus.FINISHED, CourseStatus.HIDDEN])
def test_course_registration_closes_for_new_members(
    app: Flask, mock_course: Any, mock_gitlab_oauth: object, closed_status: CourseStatus
) -> None:
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    mock_course.token = TEST_TOKEN
    registration_url = f"/{TEST_COURSE_NAME}/create_project"
    with (
        app.test_client() as client,
        patch.object(app.storage_api, "check_user_on_course", return_value=False),
        patch.object(app.storage_api, "sync_user_on_course") as sync_membership,
        patch.object(app.rms_api, "create_project") as create_repo,
    ):
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(registration_url)
        assert response.status_code == HTTPStatus.OK
        csrf_token = BeautifulSoup(response.data, "html.parser").find("input", {"name": "csrf_token"})["value"]
        mock_course.status = closed_status

        closed_page = client.get(registration_url, follow_redirects=True)
        assert b"Registration is closed for this course." in closed_page.data
        assert b"Join course" not in closed_page.data

        for secret in (mock_course.registration_secret, mock_course.token):
            response = client.post(registration_url, data={"csrf_token": csrf_token, "secret": secret})
            assert response.status_code == HTTPStatus.FOUND
            assert response.location == "/"

    create_repo.assert_not_called()
    sync_membership.assert_not_called()


def test_create_project_renders_error_instead_of_500_when_rms_fails(app, mock_course, mock_gitlab_oauth):
    """Regression: a failing RMS must not blow up the enrollment form with a 500.

    ``create_project`` used to catch only ``gitlab.GitlabError``. Every RMS backend raises
    ``RmsApiException`` instead, so on SourceCraft any backend failure (exhausted cloud quota,
    taken slug, API outage) escaped the handler and Flask returned a bare 500. Students saw a
    broken page with no idea whether it was their fault.
    """
    CSRFProtect(app)
    mock_course.token = TEST_TOKEN
    with app.test_request_context():
        with (
            app.test_client() as client,
            patch.object(app.storage_api, "check_user_on_course", return_value=False),
            patch.object(
                app.rms_api,
                "create_project",
                side_effect=RmsApiException("Failed to create repo: {'error_code': 'ResourceExhausted'}"),
            ),
        ):
            set_session(client, build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth

            response = client.get(f"/{TEST_COURSE_NAME}/create_project")
            soup = BeautifulSoup(response.data, "html.parser")
            csrf_token = soup.find("input", {"name": "csrf_token"})["value"]

            response = client.post(
                f"/{TEST_COURSE_NAME}/create_project",
                data={"csrf_token": csrf_token, "secret": mock_course.registration_secret},
            )

            assert response.status_code == HTTPStatus.OK
            body = response.data.decode()
            # The user stays on the enrollment form, not on the signup page.
            assert "Secret Code" in body
            # Backend-internal detail is logged, not shown.
            assert "ResourceExhausted" not in body
            assert "course staff" in body


def test_create_project_still_reports_gitlab_errors(app, mock_course, mock_gitlab_oauth):
    """The GitLab path keeps surfacing its own message, now on the create_project page."""
    CSRFProtect(app)
    mock_course.token = TEST_TOKEN
    with app.test_request_context():
        with (
            app.test_client() as client,
            patch.object(app.storage_api, "check_user_on_course", return_value=False),
            patch.object(
                app.rms_api,
                "create_project",
                side_effect=gitlab.GitlabError("boom", response_code=403),
            ),
        ):
            set_session(client, build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth

            response = client.get(f"/{TEST_COURSE_NAME}/create_project")
            soup = BeautifulSoup(response.data, "html.parser")
            csrf_token = soup.find("input", {"name": "csrf_token"})["value"]

            response = client.post(
                f"/{TEST_COURSE_NAME}/create_project",
                data={"csrf_token": csrf_token, "secret": mock_course.registration_secret},
            )

            assert response.status_code == HTTPStatus.OK
            body = response.data.decode()
            assert "boom" in body
            assert "Secret Code" in body


@pytest.mark.parametrize("page", ["", "database", "create_project"])
def test_enrolled_user_without_repo_access_is_sent_to_recovery(app, mock_gitlab_oauth, page: str) -> None:
    app.oauth = mock_gitlab_oauth
    with app.test_client() as client, patch.object(app.rms_api, "check_user_has_repo_access", return_value=False):
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(f"/{TEST_COURSE_NAME}/{page}")
    assert response.status_code == HTTPStatus.FOUND
    assert response.location == f"/{TEST_COURSE_NAME}/recover_project"


def test_recovery_repairs_access_to_an_existing_repository(app, mock_gitlab_oauth) -> None:
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    project_path = f"{TEST_STUDENTS_GROUP}/{TEST_USERNAME}"
    original_project = app.rms_api.projects[project_path]
    with (
        app.test_client() as client,
        patch.object(app.rms_api, "check_user_has_repo_access", return_value=False),
        patch.object(app.rms_api, "create_project", wraps=app.rms_api.create_project) as create_repo,
        patch.object(app.storage_api, "sync_user_on_course") as sync_membership,
    ):
        set_session(client, build_test_session(include_manytask=True))
        recovery = client.get(f"/{TEST_COURSE_NAME}/recover_project")
        assert b"Restore repository access" in recovery.data
        assert b"lost or deleted" not in recovery.data
        assert create_repo.call_count == 0
        csrf_token = BeautifulSoup(recovery.data, "html.parser").find("input", {"name": "csrf_token"})["value"]
        response = client.post(f"/{TEST_COURSE_NAME}/recover_project", data={"csrf_token": csrf_token})
    assert response.status_code == HTTPStatus.FOUND
    create_repo.assert_called_once()
    sync_membership.assert_not_called()
    assert app.rms_api.projects[project_path] is original_project


def test_failed_enrollment_can_retry_existing_repository_before_membership_is_saved(
    app, mock_course, mock_gitlab_oauth
) -> None:
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    mock_course.token = TEST_TOKEN
    project_path = f"{TEST_STUDENTS_GROUP}/{TEST_USERNAME}"
    original_project = app.rms_api.projects[project_path]
    enrolled = False

    def save_membership(*args: Any) -> None:
        nonlocal enrolled
        enrolled = True

    with (
        app.test_client() as client,
        patch.object(app.storage_api, "check_user_on_course", side_effect=lambda *args: enrolled),
        patch.object(app.storage_api, "sync_user_on_course", side_effect=save_membership) as sync_membership,
    ):
        set_session(client, build_test_session(include_manytask=True))
        enrollment = client.get(f"/{TEST_COURSE_NAME}/create_project")
        csrf_token = BeautifulSoup(enrollment.data, "html.parser").find("input", {"name": "csrf_token"})["value"]
        payload = {"csrf_token": csrf_token, "secret": mock_course.registration_secret}
        with patch.object(app.rms_api, "create_project", side_effect=RmsApiException("role grant failed")):
            first = client.post(f"/{TEST_COURSE_NAME}/create_project", data=payload)
        assert first.status_code == HTTPStatus.OK
        assert b"course staff" in first.data
        assert not enrolled
        sync_membership.assert_not_called()
        second = client.post(f"/{TEST_COURSE_NAME}/create_project", data=payload)
    assert second.status_code == HTTPStatus.FOUND
    sync_membership.assert_called_once_with(TEST_COURSE_NAME, TEST_USERNAME, False)
    assert enrolled
    assert app.rms_api.projects[project_path] is original_project


def test_unseeded_mock_identity_reaches_registration(app: Flask, mock_gitlab_oauth: Any) -> None:
    app.auth_api = MockAuthApi()
    app.oauth = mock_gitlab_oauth
    with app.test_client() as client:
        response = client.get("/login_finish?code=mock-code")
        assert response.status_code == HTTPStatus.FOUND
        assert response.location == "/signup_finish"
        with client.session_transaction() as auth_session:
            assert auth_session["auth"]["username"] == app.auth_api.user.username
            assert "rms" not in auth_session
            assert "manytask" not in auth_session
