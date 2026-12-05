"""Isolated test application with real templates, HTTP routes and PostgreSQL."""

import os
import signal
from collections.abc import Iterator
from contextlib import contextmanager
from unittest.mock import patch

import yaml
from flask import Response, redirect, session
from testcontainers.postgres import PostgresContainer
from werkzeug.serving import make_server

from manytask.course import CourseConfig, CourseStatus
from manytask.main import CustomFlask, create_app
from manytask.mock_auth import MockAuthApi
from tests.helpers import build_mock_session

ADMIN = "mock_user"
COURSE = "browser-course"
STUDENT = "browser-student"


@contextmanager
def browser_app(database_url: str) -> Iterator[CustomFlask]:
    os.environ.update(
        DATABASE_URL=database_url,
        APPLY_MIGRATIONS="true",
        INITIAL_INSTANCE_ADMIN=ADMIN,
        FLASK_SECRET_KEY="browser-fixture-signing-key",
        TESTING="true",
    )
    # This application runs only in the browser fixture subprocess.
    with patch("manytask.main._logging_config", return_value={"version": 1}):
        app = create_app(test=True)
    app.app_config.rms = "gitlab"
    app.app_config.gitlab_url = "https://gitlab.example.test"
    app.app_config.gitlab_oauth_url = app.app_config.gitlab_url
    assert isinstance(app.auth_api, MockAuthApi)

    admin = app.rms_api.register_new_user(ADMIN, "Test", "Admin", "admin@example.test", "fixture-password")
    student = app.rms_api.register_new_user(STUDENT, "Test", "Student", "student@example.test", "fixture-password")
    auth_id = app.auth_api.user.id
    storage = app.storage_api
    storage.update_or_create_user(ADMIN, "Test", "Admin", admin.id, auth_id=auth_id)
    storage.update_or_create_user(STUDENT, "Test", "Student", student.id, auth_id=auth_id + 1)
    group = app.rms_api.create_namespace_group("HSE", "hse")
    storage.create_namespace("HSE", "hse", None, group, ADMIN)

    settings = CourseConfig(
        course_name=COURSE,
        namespace_id=None,
        gitlab_course_group="browser",
        gitlab_course_public_repo="browser/public",
        gitlab_course_students_group="browser/students",
        gitlab_default_branch="main",
        registration_secret="fixture-secret",
        token="fixture-course-token",
        show_allscores=True,
        status=CourseStatus.IN_PROGRESS,
    )
    storage.create_course(settings)
    app.store_config(
        COURSE,
        yaml.safe_load(
            """
            version: 1
            status: in_progress
            ui: {task_url_template: "https://gitlab.example.test/browser/public"}
            deadlines:
              timezone: UTC
              schedule:
                - group: exercise
                  start: 2020-01-01 00:00
                  end: 2090-01-01 00:00
                  tasks:
                    - {task: add, score: 100, min_score: 50, is_large: true}
            """
        ),
    )
    for user in (admin, student):
        storage.sync_user_on_course(COURSE, user.username, course_admin=user == admin)
        app.rms_api.create_project(
            user, settings.gitlab_course_students_group, settings.gitlab_course_public_repo, ".gitlab-ci.yml", []
        )
    storage.store_score(COURSE, STUDENT, "add", lambda *_: 0, is_solved=False)
    admin_record = storage.get_stored_user_by_auth_id(auth_id)
    assert admin_record is not None

    @app.get("/__browser_test_sign_in")
    def sign_in() -> Response:
        session.update(build_mock_session(ADMIN, user_auth_id=auth_id, rms_id=admin.id, user_id=admin_record.user_id))
        return redirect("/")

    yield app


if __name__ == "__main__":
    with PostgresContainer("postgres:17") as postgres, browser_app(postgres.get_connection_url()) as app:
        with make_server("127.0.0.1", int(os.environ["MANYTASK_BROWSER_PORT"]), app) as http_server:

            def stop(*_: object) -> None:
                raise KeyboardInterrupt

            signal.signal(signal.SIGTERM, stop)
            try:
                http_server.serve_forever()
            except KeyboardInterrupt:
                pass
