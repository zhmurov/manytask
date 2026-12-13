from dataclasses import replace
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from typing import Any
from unittest.mock import patch

import pytest
from bs4 import BeautifulSoup
from flask import Flask, render_template, url_for
from flask.testing import FlaskClient
from flask_wtf import CSRFProtect

from manytask.abstract import (
    StoredUser,
)
from manytask.config import ManytaskGroupConfig, ManytaskTaskConfig
from manytask.course import CourseStatus
from manytask.database import CourseNotEmptyError
from manytask.web import _private_repo_form_error
from tests import web_fixtures
from tests.constants import (
    GITLAB_BASE_URL,
    TEST_CLIENT_PROFILE_SESSION_VERSION,
    TEST_COURSE_NAME,
    TEST_FIRST_NAME,
    TEST_GITLAB_SESSION_VERSION,
    TEST_LAST_NAME,
    TEST_RMS_ID,
    TEST_TOKEN,
    TEST_USER_ID,
    TEST_USERNAME,
)
from tests.helpers import (
    MockCourseBase,
    build_test_session,
    make_created_course_mock,
    set_session,
)

app = web_fixtures.app
mock_course = web_fixtures.mock_course
mock_storage_api = web_fixtures.mock_storage_api
setup_environment = web_fixtures.setup_environment


@pytest.mark.parametrize(
    ("path", "use_template", "language", "expected"),
    [
        ("new-course/private", False, "", None),
        ("new-course/nested/private", False, "", None),
        ("other-course/private", False, "", "inside the course group"),
        ("new-course/..", False, "", "Private repository path"),
        ("new-course/public", False, "", "different paths"),
        ("new-course/private", True, "", "Select a supported"),
        ("new-course/private", True, "python", None),
    ],
)
def test_private_repo_form_validation(path, use_template, language, expected):
    error = _private_repo_form_error("gitlab", path, "new-course", "new-course/public", use_template, language)
    assert (error is None) if expected is None else expected in error


def test_create_course_provisions_selected_private_template(app, mock_gitlab_oauth):
    app.storage_api.stored_user.instance_admin = True
    app.oauth = mock_gitlab_oauth
    app.app_config.gitlab_oauth_url = GITLAB_BASE_URL
    with (
        app.test_client() as client,
        patch("manytask.web.validate_csrf"),
        patch("manytask.web.check_course_creation_namespace_permission", return_value=(None, None, None, None)),
        patch.object(app.storage_api, "get_course_id_by_name", return_value=None, create=True),
        patch.object(app.storage_api, "create_course", return_value=True, create=True) as create_course,
    ):
        set_session(client, build_test_session(include_manytask=True))
        response = client.post(
            "/instance_admin/courses/new",
            data={
                "csrf_token": "test",
                "namespace_id": "0",
                "unique_course_name": "new-course",
                "course_group": "new-course",
                "course_public_repo": "new-course/public",
                "course_students_group": "new-course/students",
                "default_branch": "main",
                "registration_secret": "secret",
                "token": "token",
                "create_private_repo": "on",
                "private_repo_path": "new-course/materials/private",
                "use_course_template": "on",
                "template_language": "python",
            },
        )

    assert response.status_code == HTTPStatus.FOUND
    assert app.rms_api.projects["new-course/materials/private"].visibility == "private"
    assert app.rms_api.projects["new-course/materials/private"].ci_variables["MANYTASK_TOKEN"] == "token"
    assert app.rms_api.projects["new-course/public"].ci_variables["MANYTASK_TOKEN"] == "token"
    assert app.rms_api.groups["new-course/students"].ci_variables["MANYTASK_TOKEN"] == "token"
    settings = create_course.call_args.args[0]
    assert settings.links["Private repository"] == f"{GITLAB_BASE_URL}/new-course/materials/private"


def test_create_course_configures_manytask_token(app: Any, mock_gitlab_oauth: Any) -> None:
    app.storage_api.stored_user.instance_admin = True
    app.oauth = mock_gitlab_oauth
    with (
        app.test_client() as client,
        patch("manytask.web.validate_csrf"),
        patch("manytask.web.check_course_creation_namespace_permission", return_value=(None, None, None, None)),
        patch.object(app.storage_api, "get_course_id_by_name", return_value=None, create=True),
        patch.object(app.storage_api, "create_course", return_value=True, create=True) as create_course,
    ):
        set_session(client, build_test_session(include_manytask=True))
        response = client.post(
            "/instance_admin/courses/new",
            data={
                "csrf_token": "test",
                "namespace_id": "0",
                "unique_course_name": "new-course",
                "course_group": "new-course",
                "course_public_repo": "new-course/public",
                "course_students_group": "new-course/students",
                "default_branch": "main",
                "registration_secret": "secret",
                "token": "token",
            },
        )

    assert response.status_code == HTTPStatus.FOUND
    assert app.rms_api.projects["new-course/public"].ci_variables["MANYTASK_TOKEN"] == "token"
    assert app.rms_api.groups["new-course/students"].ci_variables["MANYTASK_TOKEN"] == "token"
    settings = create_course.call_args.args[0]
    assert settings.token == "token"


def test_healthcheck(app):
    with app.test_request_context():
        response = app.test_client().get("/healthcheck")
        assert response.status_code == HTTPStatus.OK
        assert response.data == b"OK"


def test_course_page_not_ready(app, mock_gitlab_oauth):
    with (
        app.test_request_context(),
        patch.object(app.storage_api, "get_course") as mock_get_course,
    ):
        mock_get_course.return_value = make_created_course_mock()
        app.oauth = mock_gitlab_oauth
        response = app.test_client().get(f"/{TEST_COURSE_NAME}/")
        assert response.status_code == HTTPStatus.FOUND
        assert response.headers["Location"] == f"/{TEST_COURSE_NAME}/not_ready"


def test_course_page_invalid_session(app, mock_gitlab_oauth):
    with app.test_request_context():
        app.oauth = mock_gitlab_oauth
        response = app.test_client().get(f"/{TEST_COURSE_NAME}/")
        assert response.status_code == HTTPStatus.FOUND
        assert response.location == url_for("root.signup")


def test_course_page_only_with_valid_session(app, mock_gitlab_oauth):
    with app.test_request_context():
        with (
            app.test_client() as client,
            patch.object(app.storage_api, "check_user_on_course") as mock_check_user_on_course,
        ):
            with client.session_transaction() as sess:
                sess.update(build_test_session())
            app.oauth = mock_gitlab_oauth
            mock_check_user_on_course.return_value = False
            response = client.get(f"/{TEST_COURSE_NAME}/")
            assert response.status_code == HTTPStatus.FOUND
            assert response.location == f"/{TEST_COURSE_NAME}/create_project"


@pytest.mark.parametrize(
    "page", ["/", f"/{TEST_COURSE_NAME}/", f"/{TEST_COURSE_NAME}/database", "/instance_admin/panel"]
)
def test_profile_form_returns_to_its_page(app: Any, mock_gitlab_oauth: Any, page: str) -> None:
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    app.storage_api.stored_user.instance_admin = True

    with (
        app.test_client() as client,
        patch.object(app.storage_api, "get_all_users", return_value=[app.storage_api.stored_user], create=True),
        patch.object(app.storage_api, "update_user_profile", create=True) as update_profile,
    ):
        set_session(client, build_test_session(include_manytask=True))
        profile_page = client.get(page)
        assert profile_page.status_code == HTTPStatus.OK
        form = BeautifulSoup(profile_page.data, "html.parser").select_one("#changeUserInfoForm")
        assert form is not None
        form_data = {field["name"]: field["value"] for field in form.select('input[type="hidden"]')}
        form_data.update(username=TEST_USERNAME, first_name=TEST_FIRST_NAME, last_name=TEST_LAST_NAME)

        response = client.post(form["action"], data=form_data, headers={"Referer": "https://example.invalid/"})

    assert response.status_code == HTTPStatus.FOUND
    assert response.location == page
    update_profile.assert_called_once_with(TEST_USERNAME, TEST_FIRST_NAME, TEST_LAST_NAME)


@pytest.mark.parametrize(
    ("return_to", "return_course"),
    [("", ""), ("unsupported", TEST_COURSE_NAME), ("course.course_page", "group/course")],
)
def test_profile_update_falls_back_to_course_list(
    app: Any, mock_gitlab_oauth: Any, return_to: str, return_course: str
) -> None:
    app.oauth = mock_gitlab_oauth
    with (
        app.test_client() as client,
        patch("manytask.web.validate_csrf"),
        patch.object(app.storage_api, "update_user_profile", create=True),
    ):
        set_session(client, build_test_session(include_manytask=True))
        response = client.post(
            "/update_profile",
            data={"username": TEST_USERNAME, "return_to": return_to, "return_course": return_course},
            headers={"Referer": f"http://localhost/{TEST_COURSE_NAME}/"},
        )

    assert response.status_code == HTTPStatus.FOUND
    assert response.location == "/"


@pytest.mark.parametrize("page", ["", "database"])
def test_personal_task_order_is_only_offered_on_assignments(app, mock_gitlab_oauth, page):
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    with app.test_client() as client:
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(f"/{TEST_COURSE_NAME}/{page}")
    assert response.status_code == HTTPStatus.OK
    soup = BeautifulSoup(response.data, "html.parser")
    control = soup.find("button", id="task-group-order")
    if page == "database":
        assert control is None
        return
    assert control is not None
    assert control["type"] == "button"
    assert control.get_text(strip=True) == "Show oldest first"
    assert control["data-username"] == TEST_USERNAME
    assert control["data-course-name"] == TEST_COURSE_NAME


@pytest.mark.parametrize(
    ("scores", "max_scores", "fully_solved"),
    [
        ({"task1": 100, "task2": 100}, [100, 100], True),
        ({"task1": 120, "task2": 110}, [100, 100], True),
        ({"task1": 200, "task2": 90}, [100, 100], False),
        ({"task1": 100, "task2": 0}, [100, 100], False),
        ({"task1": 100}, [100, 100], False),
        ({}, [0], True),
        ({}, [], False),
    ],
)
def test_course_page_marks_only_fully_solved_groups(
    app: Any, mock_gitlab_oauth: Any, scores: dict[str, int], max_scores: list[int], fully_solved: bool
) -> None:
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    start = datetime(2020, 1, 1, tzinfo=timezone.utc)
    group = ManytaskGroupConfig(
        group="Homework",
        start=start,
        end=start + timedelta(days=7),
        tasks=[
            ManytaskTaskConfig(task=f"task{index}", score=score, is_bonus=index > 1)
            for index, score in enumerate(max_scores, start=1)
        ],
    )
    with (
        app.test_client() as client,
        patch.object(app.storage_api, "get_groups", return_value=[group]),
        patch.object(app.storage_api, "get_scores", return_value=scores),
    ):
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(f"/{TEST_COURSE_NAME}/")

    assert response.status_code == HTTPStatus.OK
    soup = BeautifulSoup(response.data, "html.parser")
    control = soup.find("button", id="solved-last")
    assert control is not None
    assert control.get_text(strip=True) == "Hide solved"
    assert control["aria-pressed"] == "false"
    rendered_group = soup.select_one("#task-groups > [data-group-solved]")
    assert rendered_group is not None
    assert rendered_group["data-group-solved"] == str(fully_solved).lower()
    assert not rendered_group.has_attr("hidden")
    assert soup.find("script", src="/static/js/solved-last.js?v=2") is not None


def test_course_page_uses_rms_username_for_project_existence_check(app, mock_gitlab_oauth):
    """Regression for the SourceCraft ``SlugIsNotAvailable`` 500 on enrollment.

    ``check_project_exists`` must be called with the RMS-native username (as stored in
    ``session['rms']['username']``), not the auth-provider login (``session['auth']['username']``).
    Otherwise, for users whose SC username differs from their Yandex login (e.g. Yandex ``Ps5``
    -> SC ``ps5-1``), the existence check produces a false negative and sends them to recovery
    even though their repository exists.
    """
    CSRFProtect(app)
    with app.test_request_context():
        with (
            app.test_client() as client,
            patch.object(app.rms_api, "check_project_exists", return_value=False) as mock_check,
        ):
            # Simulate divergent identities: auth session has Yandex login, RMS session has SC username.
            session_data = build_test_session()
            session_data["rms"]["username"] = "ps5-1"
            session_data["auth"]["username"] = "Ps5"
            session_data["manytask"] = {
                "version": 1.0,
                "user_id": TEST_USER_ID,
                "username": "Ps5",  # stored username is auth login
            }
            with client.session_transaction() as sess:
                sess.update(session_data)
            app.oauth = mock_gitlab_oauth

            client.get(f"/{TEST_COURSE_NAME}/")

            mock_check.assert_called_once()
            call_kwargs = mock_check.call_args.kwargs
            assert call_kwargs["project_name"] == "ps5-1", (
                "Existence check must use the RMS-native username so the slug matches what "
                "create_project builds; got the auth login instead, which is the reported bug."
            )


def test_index_shows_profile_menu(app, mock_gitlab_oauth):
    """
    The course list page should show the user menu
    """
    CSRFProtect(app)
    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess["auth"] = {
                    "version": TEST_GITLAB_SESSION_VERSION,
                    "username": TEST_USERNAME,
                    "user_auth_id": TEST_USER_ID,
                    "access_token": TEST_TOKEN,
                    "refresh_token": TEST_TOKEN,
                }
                sess["rms"] = {
                    "version": TEST_CLIENT_PROFILE_SESSION_VERSION,
                    "rms_id": TEST_RMS_ID,
                    "username": TEST_USERNAME,
                }
                sess["manytask"] = {
                    "version": 1.5,
                    "user_id": TEST_USER_ID,
                    "username": TEST_USERNAME,
                }
            app.oauth = mock_gitlab_oauth
            response = client.get("/")
            assert response.status_code == HTTPStatus.OK
            body = response.data.decode()
            assert "nav-user-menu" in body
            assert "changeUserInfoModal" in body
            assert TEST_USERNAME in body


def test_index_renders_list_and_table_views(app, mock_gitlab_oauth):
    """The course list page should offer both the list and the table view."""
    CSRFProtect(app)
    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth
            response = client.get("/")
            assert response.status_code == HTTPStatus.OK
            body = response.data.decode()

            # Both view containers and the toggle button are present.
            assert 'id="coursesListView"' in body
            assert 'id="coursesTableView"' in body
            assert 'id="toggleViewBtn"' in body
            assert 'id="courses-table"' in body
            # Tabulator assets are loaded.
            assert "tabulator" in body
            assert "tabulator-theme.js" in body


def test_courses_template_without_admin_namespaces(app):
    """An older route without namespace data can still render the course list."""
    with app.test_request_context():
        body = render_template(
            "courses.html", courses=[], status_order=[], can_create_courses=False, is_instance_admin=False
        )

    assert "const adminNamespacesData = [];" in body


def test_index_edit_flag_hidden_for_regular_user(app, mock_gitlab_oauth):
    """A regular user must not receive an editable course in the table data."""
    CSRFProtect(app)
    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth
            response = client.get("/")
            assert response.status_code == HTTPStatus.OK
            body = response.data.decode()
            # can_edit is serialized into the embedded courses JSON; a regular
            # user (no namespace access) can never edit.
            assert '"can_edit": true' not in body
            assert "createNamespaceModal" not in body
            assert "create-namespace.js" not in body


def test_index_edit_flag_present_for_instance_admin(app, mock_gitlab_oauth):
    """An instance admin sees an editable course in the table data."""
    CSRFProtect(app)
    app.storage_api.stored_user.instance_admin = True
    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth
            response = client.get("/")
            assert response.status_code == HTTPStatus.OK
            body = response.data.decode()
            assert '"can_edit": true' in body
            assert "/instance_admin/courses/test_course_names/edit" in body


@pytest.mark.parametrize("with_namespace", [True, False], ids=["existing_namespace", "first_namespace"])
def test_index_namespace_creation_for_instance_admin(app: Any, mock_gitlab_oauth: Any, with_namespace: bool) -> None:
    CSRFProtect(app)
    namespace = MockCourseBase()
    namespace.id = 1
    namespace.name = "Test namespace"
    namespace.slug = "test-namespace"
    namespace.description = None
    namespace.gitlab_group_id = 1

    app.storage_api.stored_user.instance_admin = True
    app.storage_api.get_all_namespaces = lambda: [namespace] if with_namespace else []
    app.storage_api.get_namespace_users = lambda _namespace_id: []
    app.storage_api.get_namespace_courses = lambda _namespace_id: []

    with app.test_request_context():
        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            app.oauth = mock_gitlab_oauth

            response = client.get("/")

    assert response.status_code == HTTPStatus.OK
    body = response.data.decode()
    soup = BeautifulSoup(body, "html.parser")
    create_button = soup.find("button", attrs={"data-bs-target": "#createNamespaceModal"})
    assert create_button is not None
    assert create_button.get_text(" ", strip=True) == "Create namespace"
    assert soup.find("div", id="createNamespaceModal") is not None
    assert "create-namespace.js" in body
    if with_namespace:
        assert "Namespaces you administer" in body
        assert body.index('id="admin-namespaces-table"') < body.index('data-bs-target="#createNamespaceModal"')


def test_not_ready(app):
    with app.test_request_context():
        with (
            app.test_client() as client,
            patch.object(app.storage_api, "check_if_instance_admin") as mock_check_if_instance_admin,
        ):
            with client.session_transaction() as sess:
                sess.update(build_test_session(include_manytask=True))
            mock_check_if_instance_admin.return_value = True
            response = client.get(f"/{TEST_COURSE_NAME}/not_ready")
            assert response.status_code == HTTPStatus.FOUND


def test_not_ready_anonymous(app, mock_course):
    """Anonymous users (no session) must see the not_ready page, not a 500."""
    with app.test_request_context():
        with patch.object(mock_course, "status", CourseStatus.CREATED):
            response = app.test_client().get(f"/{TEST_COURSE_NAME}/not_ready")
            assert response.status_code == HTTPStatus.OK


def check_admin_in_data(response, check_true):
    assert response.status_code == HTTPStatus.OK
    if check_true:
        assert b'class="adm-badge' in response.data
    else:
        assert b'class="adm-badge' not in response.data


def check_admin_status_code(response, check_true):
    if check_true:
        assert response.status_code != HTTPStatus.FORBIDDEN
    else:
        assert response.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.parametrize(
    "path_and_func",
    [
        [f"/{TEST_COURSE_NAME}/", check_admin_in_data],
        [f"/{TEST_COURSE_NAME}/database", check_admin_in_data],
    ],
)
@pytest.mark.parametrize("debug", [False, True])
@pytest.mark.parametrize("get_param_admin", ["true", "1", "yes", None, "false", "0", "no", "random_value"])
def test_course_page_user_sync(app, mock_gitlab_oauth, mock_course, path_and_func, debug, get_param_admin):
    path, check_func = path_and_func
    CSRFProtect(app)

    if get_param_admin is not None:
        path += f"?admin={get_param_admin}"

    with app.test_request_context():
        with app.test_client() as client:
            set_session(client, build_test_session())

            app.oauth = mock_gitlab_oauth
            app.debug = debug

            # not instance admin, not course admin
            response = client.get(path)

            if app.debug:
                # in debug admin flag is the same as get param
                check_func(response, get_param_admin in ("true", "1", "yes", None))
            else:
                check_func(response, False)

            set_session(client, build_test_session())

            app.storage_api.course_admin = True

            # not instance admin, but course admin
            response = client.get(path)

            if app.debug:
                # in debug admin flag is the same as get param
                check_func(response, get_param_admin in ("true", "1", "yes", None))
            else:
                check_func(response, True)

            set_session(client, build_test_session())

            app.storage_api.course_admin = False
            app.storage_api.stored_user.instance_admin = True

            # instance admin => course admin
            response = client.get(path)

            if app.debug:
                # in debug admin flag is the same as get param
                check_func(response, get_param_admin in ("true", "1", "yes", None))
            else:
                check_func(response, True)


# ----- Course access table on the edit page -----


def _get_edit_course_page(
    app: Any, mock_gitlab_oauth: Any, course_users: list[tuple[StoredUser, bool]] | None = None
) -> BeautifulSoup:
    """Open the course edit page as an instance admin and return the parsed HTML."""
    CSRFProtect(app)  # the settings form renders a csrf_token
    app.storage_api.stored_user.instance_admin = True
    app.storage_api.course_admin = True  # required by the requires_course_admin guard
    app.storage_api.get_course_users_with_admin_status = lambda _course_name: course_users or []

    with app.test_request_context(), app.test_client() as client:
        app.oauth = mock_gitlab_oauth
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(url_for("instance_admin.edit_course", course_name=TEST_COURSE_NAME))
        assert response.status_code == HTTPStatus.OK
        return BeautifulSoup(response.data, "html.parser")


def test_edit_course_renders_access_table(app, mock_gitlab_oauth):
    soup = _get_edit_course_page(app, mock_gitlab_oauth)

    assert soup.find(id="course-access-table") is not None
    assert soup.find(id="access-filter-value") is not None
    assert soup.find(id="access-filter-clear") is not None


@pytest.mark.parametrize("status", [CourseStatus.CREATED, CourseStatus.HIDDEN, CourseStatus.FINISHED])
def test_edit_course_explains_closed_registration(
    app: Flask, mock_course: Any, mock_gitlab_oauth: Any, status: CourseStatus
) -> None:
    mock_course.status = status
    soup = _get_edit_course_page(app, mock_gitlab_oauth)

    assert f'Registration is closed because the course status is "{status.value}".' in soup.get_text(" ", strip=True)
    assert soup.find("a", href=f"/{TEST_COURSE_NAME}/create_project") is None


@pytest.mark.parametrize("members", ["empty", "already_admin", "eligible"])
def test_edit_course_grants_admin_only_to_eligible_members(app: Any, mock_gitlab_oauth: Any, members: str) -> None:
    enrolled_user = replace(app.storage_api.stored_user, username="enrolled-student")
    existing_admin = replace(app.storage_api.stored_user, username="existing-admin")
    non_member = replace(app.storage_api.stored_user, username="not-enrolled")
    app.storage_api.get_all_users = lambda: [enrolled_user, existing_admin, non_member]
    course_users = [] if members == "empty" else [(existing_admin, True)]
    if members == "eligible":
        course_users.append((enrolled_user, False))

    soup = _get_edit_course_page(app, mock_gitlab_oauth, course_users)
    modal = soup.find(id="grantCourseAdminModal")
    assert modal is not None
    assert [option["value"] for option in modal.select("#userToGrant option")] == (
        [enrolled_user.username] if members == "eligible" else []
    )
    assert modal.find(id="grantCourseAdminSubmit").has_attr("disabled") == (members != "eligible")
    if members == "eligible":
        assert "Only users enrolled on this course" in modal.get_text()
        assert modal.find(id="grantCourseAdminEmpty") is None
    else:
        empty_state = modal.find(id="grantCourseAdminEmpty")
        assert empty_state["role"] == "status"
        assert "Users must be enrolled" in empty_state.get_text()
        assert empty_state.find("a")["href"] == f"/{TEST_COURSE_NAME}/create_project"


def test_edit_course_has_no_program_manager_control(app, mock_gitlab_oauth):
    """Program managers are managed on the namespace panel, not from the course page."""
    soup = _get_edit_course_page(app, mock_gitlab_oauth)

    assert soup.find(id="assignProgramManagerModal") is None
    assert soup.find("button", {"data-bs-target": "#assignProgramManagerModal"}) is None


@pytest.fixture
def course_admin_client(app: Flask, mock_gitlab_oauth: Any) -> Any:
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    app.storage_api.course_admin = True
    app.storage_api.get_course_users_with_admin_status = lambda _course_name: []
    with app.test_client() as client:
        set_session(client, build_test_session(include_manytask=True))
        yield client


def _course_delete_form(client: FlaskClient) -> Any:
    response = client.get(f"/instance_admin/courses/{TEST_COURSE_NAME}/edit")
    assert response.status_code == HTTPStatus.OK
    return BeautifulSoup(response.data, "html.parser").find(id="deleteCourseModal").find("form")


def test_course_admin_can_delete_empty_course(app: Flask, course_admin_client: FlaskClient) -> None:
    form = _course_delete_form(course_admin_client)
    assert form.find("input", {"name": "confirmation_name"})["required"] == ""
    assert form.find("button", {"type": "submit"}).has_attr("disabled")
    assert form.find(id="deleteCourseError")["role"] == "alert"
    with patch.object(app.storage_api, "delete_course", create=True, return_value=True) as delete:
        response = course_admin_client.post(
            form["action"],
            data={
                "csrf_token": form.find("input", {"name": "csrf_token"})["value"],
                "confirmation_name": TEST_COURSE_NAME,
            },
        )
    delete.assert_called_once_with(TEST_COURSE_NAME)
    assert response.status_code == HTTPStatus.OK
    assert response.json == {"redirect_url": "/"}
    with course_admin_client.session_transaction() as session:
        assert ("success", f"Course '{TEST_COURSE_NAME}' deleted successfully.") in session["_flashes"]


@pytest.mark.parametrize("confirmation", [None, "", "wrong", TEST_COURSE_NAME.upper(), f" {TEST_COURSE_NAME}"])
def test_delete_course_requires_exact_name(
    app: Flask, course_admin_client: FlaskClient, confirmation: str | None
) -> None:
    form = _course_delete_form(course_admin_client)
    data = {"csrf_token": form.find("input", {"name": "csrf_token"})["value"]}
    if confirmation is not None:
        data["confirmation_name"] = confirmation
    with patch.object(app.storage_api, "delete_course", create=True) as delete:
        response = course_admin_client.post(form["action"], data=data)
    delete.assert_not_called()
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert "Course name does not match" in response.json["error"]


def test_delete_populated_course_shows_error(app: Flask, course_admin_client: FlaskClient) -> None:
    form = _course_delete_form(course_admin_client)
    message = "Cannot delete this course because users are already registered."
    with patch.object(
        app.storage_api, "delete_course", create=True, side_effect=CourseNotEmptyError(message)
    ) as delete:
        response = course_admin_client.post(
            form["action"],
            data={
                "csrf_token": form.find("input", {"name": "csrf_token"})["value"],
                "confirmation_name": TEST_COURSE_NAME,
            },
        )
    delete.assert_called_once_with(TEST_COURSE_NAME)
    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json == {"error": message}
    with course_admin_client.session_transaction() as session:
        assert not session.get("_flashes")


def test_delete_course_requires_admin(app: Flask, course_admin_client: FlaskClient) -> None:
    form = _course_delete_form(course_admin_client)
    app.storage_api.course_admin = False
    with patch.object(app.storage_api, "delete_course", create=True) as delete:
        response = course_admin_client.post(
            form["action"],
            data={
                "csrf_token": form.find("input", {"name": "csrf_token"})["value"],
                "confirmation_name": TEST_COURSE_NAME,
            },
        )
    delete.assert_not_called()
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert (
        course_admin_client.get(f"/instance_admin/courses/{TEST_COURSE_NAME}/edit").status_code == HTTPStatus.FORBIDDEN
    )


@pytest.mark.parametrize("csrf_token", [None, "invalid"])
def test_delete_course_requires_csrf(app: Flask, course_admin_client: FlaskClient, csrf_token: str | None) -> None:
    with patch.object(app.storage_api, "delete_course", create=True) as delete:
        response = course_admin_client.post(
            f"/instance_admin/courses/{TEST_COURSE_NAME}/delete",
            data={"confirmation_name": TEST_COURSE_NAME, "csrf_token": csrf_token},
        )
    delete.assert_not_called()
    assert response.status_code == HTTPStatus.BAD_REQUEST


def test_delete_course_is_post_only(app: Flask, course_admin_client: FlaskClient) -> None:
    with patch.object(app.storage_api, "delete_course", create=True) as delete:
        response = course_admin_client.get(f"/instance_admin/courses/{TEST_COURSE_NAME}/delete")
    delete.assert_not_called()
    assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED


def test_sourcecraft_pending_invitation_still_shows_course_instructions(app, mock_gitlab_oauth) -> None:
    CSRFProtect(app)
    app.oauth = mock_gitlab_oauth
    app.app_config.rms = "sourcecraft"
    with app.test_client() as client, patch.object(app.rms_api, "check_user_has_repo_access", return_value=False):
        set_session(client, build_test_session(include_manytask=True))
        response = client.get(f"/{TEST_COURSE_NAME}/")
    assert response.status_code == HTTPStatus.OK
    assert b"SourceCraft" in response.data
    assert b"invitation" in response.data


def test_course_ci_settings_show_course_values_and_secret_locations(app, mock_gitlab_oauth) -> None:
    course = app.storage_api.get_course(TEST_COURSE_NAME)
    course.token = "sample-secret-course-token"
    soup = _get_edit_course_page(app, mock_gitlab_oauth)
    settings = soup.find(id="course-ci-settings")
    assert settings is not None
    content = settings.get_text()
    assert course.gitlab_course_public_repo in content
    assert course.gitlab_course_students_group in content
    assert f"/api/{TEST_COURSE_NAME}/update_config" in content
    assert f"/api/{TEST_COURSE_NAME}/report" in content
    assert "MANYTASK_TOKEN" in content
    assert course.token not in content
    assert settings.find("dt", string="Runner") is None
    registry = settings.find("dt", string="Container registry").find_next_sibling("dd")
    registry_terms = {code.get_text() for code in registry.find_all("code")}
    assert {"$CI_REGISTRY_IMAGE", "<gitlab-host>:5050", course.gitlab_course_group} <= registry_terms
    assert {"read_registry", "write_registry", "DOCKER_AUTH_CONFIG"} <= registry_terms
    assert {"REGISTRY", "REGISTRY_USERNAME", "REGISTRY_PASSWORD", "TESTENV_IMAGE"} <= registry_terms


def test_course_ci_settings_include_sourcecraft_organization(app, mock_gitlab_oauth) -> None:
    app.app_config.rms = "sourcecraft"
    app.app_config.sourcecraft_url = "https://sourcecraft.example"
    app.app_config.sourcecraft_org_slug = "teaching-org"
    course = app.storage_api.get_course(TEST_COURSE_NAME)
    soup = _get_edit_course_page(app, mock_gitlab_oauth)
    settings = soup.find(id="course-ci-settings")
    assert settings is not None
    assert f"https://sourcecraft.example/teaching-org/{course.gitlab_course_public_repo}" in settings.get_text()
