"""Flask client fixtures for the Manytask web behavior tests."""

import os

import pytest
from flask import Flask

from manytask.abstract import (
    AuthenticatedUser,
    CourseAccessUser,
    StudentCourseScores,
    TaskScore,
)
from manytask.api import bp as api_bp
from manytask.api import namespace_bp
from manytask.course import CourseStatus, ProtectedBranchSettings
from manytask.local_config import LocalConfig
from manytask.mock_auth import MockAuthApi
from manytask.mock_rms import MockRmsApi
from manytask.web import course_bp, instance_admin_bp, root_bp
from tests.constants import (
    GITLAB_BASE_URL,
    TEST_EMAIL,
    TEST_FIRST_NAME,
    TEST_GROUP_NAME,
    TEST_LAST_NAME,
    TEST_PASSWORD,
    TEST_PUBLIC_REPO,
    TEST_SECRET,
    TEST_SECRET_KEY,
    TEST_STUDENTS_GROUP,
    TEST_TOKEN,
    TEST_USER_ID,
    TEST_USERNAME,
)
from tests.helpers import (
    MockCourseBase,
    MockStorageApiBase,
    raise_for_invalid_task,
)


@pytest.fixture
def app(mock_storage_api):
    app = Flask(
        __name__, template_folder=os.path.join(os.path.dirname(os.path.dirname(__file__)), "manytask/templates")
    )
    app.config["DEBUG"] = False
    app.config["TESTING"] = True
    app.secret_key = "test_key"
    app.register_blueprint(root_bp)
    app.register_blueprint(course_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(namespace_bp)
    app.register_blueprint(instance_admin_bp)
    app.rms_api = MockRmsApi(GITLAB_BASE_URL)
    rms_user = app.rms_api.register_new_user(TEST_USERNAME, TEST_FIRST_NAME, TEST_LAST_NAME, TEST_EMAIL, TEST_PASSWORD)
    app.rms_api.create_project(
        rms_user,
        TEST_STUDENTS_GROUP,
        TEST_PUBLIC_REPO,
        f".gitlab-ci.yml@{TEST_PUBLIC_REPO}",
        [
            ProtectedBranchSettings(
                name="main", push_access_level="developer", merge_access_level="developer", allow_force_push=True
            )
        ],
    )
    app.auth_api = MockAuthApi()
    app.auth_api.user = AuthenticatedUser(id=TEST_USER_ID, username=TEST_USERNAME)
    app.storage_api = mock_storage_api
    app.manytask_version = "1.0.0"
    app.favicon = "test_favicon"
    app.signup_template = "signup.html"
    app.signup_finish_template = "signup_finish.html"
    app.create_course_template = "create_course.html"
    app.app_config = LocalConfig.from_env()  # TODO: init with test data instead of env
    return app


@pytest.fixture
def mock_storage_api(mock_course):  # noqa: C901
    class MockStorageApi(MockStorageApiBase):
        @staticmethod
        def get_all_courses_names_with_statuses():
            return [("test_course_names", CourseStatus.CREATED)]

        @staticmethod
        def get_user_courses_names_with_statuses(_username):
            return [("test_course_names", CourseStatus.CREATED)]

        @staticmethod
        def get_scores(_course_name, _username):
            return {"task1": 100, "task2": 90}

        @staticmethod
        def get_all_scores_with_names(_course_name):
            return {
                TEST_USERNAME: StudentCourseScores(
                    username=TEST_USERNAME,
                    first_name=TEST_FIRST_NAME,
                    last_name=TEST_LAST_NAME,
                    task_scores={
                        "task1": TaskScore(100, False),
                        "task2": TaskScore(90, False),
                    },
                )
            }

        @staticmethod
        def get_stats(_course_name):
            return {"task1": {"mean": 95}, "task2": {"mean": 85}}

        @staticmethod
        def get_bonus_score(_course_name, _username):
            return 10

        def sync_user_on_course(
            self,
            course_name: str,
            username: str,
            course_admin: bool,
        ) -> None:
            self.stored_user.username = username
            self.course_admin = self.course_admin or self.stored_user.instance_admin

        @staticmethod
        def get_groups(*_args, **_kwargs):
            return []

        @staticmethod
        def get_course(_name):
            return mock_course

        @staticmethod
        def find_task(_course_name, task_name):
            raise_for_invalid_task(task_name)
            return None, None, None

        def check_if_instance_admin(self, _username):
            return self.stored_user.instance_admin

        def check_if_course_admin(self, _course_name, _username):
            return self.course_admin

        def get_course_access_users(self, _course_name):
            levels = []
            if self.stored_user.instance_admin:
                levels.append("instance_admin")
            if self.course_admin:
                levels.append("course_admin")
            if not levels:
                return []
            return [
                CourseAccessUser(
                    username=self.stored_user.username,
                    first_name=self.stored_user.first_name,
                    last_name=self.stored_user.last_name,
                    access_levels=levels,
                )
            ]

        def sync_and_get_admin_status(self, course_name: str, username: str, course_admin: bool) -> bool:
            self.course_admin = self.course_admin or course_admin
            return self.course_admin

        def max_score_started(self, _course_name):
            return 100

        def update_or_create_user(self, username: str, first_name: str, last_name: str, rms_id: int, auth_id: int):
            pass

    return MockStorageApi()


@pytest.fixture
def mock_course():
    class MockCourse(MockCourseBase):
        def __init__(self):
            super().__init__()
            self.registration_secret = TEST_SECRET
            self.gitlab_course_group = TEST_GROUP_NAME
            self.gitlab_course_public_repo = TEST_PUBLIC_REPO
            self.gitlab_course_students_group = TEST_STUDENTS_GROUP
            self.task_url_template = "https://gitlab.example.com/$GROUP_NAME/$USER_NAME/$TASK_NAME"
            self.links = {}

    return MockCourse()


@pytest.fixture(autouse=True)
def setup_environment(monkeypatch):
    monkeypatch.setenv("MANYTASK_COURSE_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("REGISTRATION_SECRET", TEST_SECRET)
    monkeypatch.setenv("FLASK_SECRET_KEY", TEST_SECRET_KEY)
    monkeypatch.setenv("TESTING", "true")
    yield
