"""Run Manytask routes against synthetic data on this loopback-only browser stand."""

import os
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import Mock

from flask import abort, session
from flask_wtf import CSRFProtect

from manytask import api, web
from manytask.abstract import AuthenticatedUser, ClientProfile, StudentCourseScores, TaskScore
from manytask.auth import set_manytask_session, set_oauth_session, set_rms_session
from manytask.course import CourseStatus
from manytask.main import CustomFlask
from manytask.mock_rms import MockRmsApi

COURSES = {
    "frontend": CourseStatus.IN_PROGRESS,
    "algorithms": CourseStatus.IN_PROGRESS,
    "archives": CourseStatus.FINISHED,
}
STAFF_ROW = 249
ROLES = {"student": 1, "teacher": 2, "owner": 3}


class Storage:
    """Supply the state used by the catalog, gradebook and its real write handlers."""

    def __init__(self) -> None:
        usernames = (f"student-{index:03}" for index in range(250))
        self.students = {
            name: StudentCourseScores(
                username=name,
                first_name="Synthetic",
                last_name=name,
                task_scores={"lab.1": TaskScore(index % 10, False), "lab.2": TaskScore(2, True)}
                if index != 1
                else {"lab.2": TaskScore(2, True)},
                comment='First, "quoted"\nSecond line' if index == 0 else None,
                final_grade=0 if index == 0 else None,
                is_admin=index == STAFF_ROW,
            )
            for index, name in enumerate(usernames)
        }

    def get_course(self, name: str) -> SimpleNamespace | None:
        if name not in COURSES:
            return None
        return SimpleNamespace(
            course_name=name,
            status=COURSES[name],
            namespace_id=None,
            gitlab_course_students_group="pilot/students",
            links={},
            show_allscores=True,
        )

    def get_user_courses_names_with_statuses(self, _username: str) -> list[tuple[str, CourseStatus]]:
        return list(COURSES.items())

    def get_all_courses_names_with_statuses(self) -> list[tuple[str, CourseStatus]]:
        return list(COURSES.items())

    def get_namespace_admin_namespaces(self, _username: str) -> list[int]:
        return []

    def get_all_namespaces(self) -> list[SimpleNamespace]:
        return []

    def check_if_instance_admin(self, username: str) -> bool:
        return username == "owner"

    def check_if_course_admin(self, _course: str, username: str) -> bool:
        return username in {"teacher", "owner"}

    def get_stored_user_by_auth_id(self, auth_id: int) -> SimpleNamespace:
        return SimpleNamespace(username=next(name for name, value in ROLES.items() if value == auth_id))

    def check_user_on_course(self, _course: str, _username: str) -> bool:
        return True

    def sync_user_on_course(self, *_args: str | bool) -> None:
        pass

    def get_scores(self, _course: str, _username: str) -> dict[str, int]:
        return {}

    def get_bonus_score(self, _course: str, _username: str) -> int:
        return 0

    def max_score_started(self, _course: str) -> int:
        return 400

    def get_grades(self, _course: str) -> SimpleNamespace:
        return SimpleNamespace(evaluate=lambda _row: 0)

    def get_course_access_users(self, _course: str) -> list[SimpleNamespace]:
        return []

    def get_groups(self, _course: str, *, enabled: bool, started: bool) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(
                name=f"week-{week}",
                tasks=[
                    SimpleNamespace(
                        name=f"lab.{number}", enabled=True, score=10, min_score=1, is_bonus=False, is_large=False
                    )
                    for number in range(week * 10 + 1, week * 10 + 11)
                ],
            )
            for week in range(4)
        ]

    def get_all_scores_with_names(self, _course: str, username: str | None = None) -> dict[str, StudentCourseScores]:
        if username is None:
            return self.students
        return {username: self.students[username]}

    def store_score(
        self,
        _course: str,
        *,
        username: str,
        task_name: str,
        update_fn: Callable[[object, int], int],
        is_solved: bool | None,
    ) -> int:
        scores = self.students[username].task_scores
        previous = scores.get(task_name, TaskScore(0, False))
        value = update_fn(None, previous.score)
        scores[task_name] = TaskScore(value, previous.is_solved if is_solved is None else is_solved)
        return value

    def update_student_comment(self, _course: str, username: str, comment: str | None) -> None:
        self.students[username].comment = comment

    def calculate_and_save_grade(self, _course: str, _username: str, _row: dict[str, object]) -> None:
        pass

    def get_effective_grade(self, _course: str, username: str) -> int | None:
        row = self.students[username]
        return row.final_grade_override if row.final_grade_override is not None else (row.final_grade or 0)

    def is_grade_overridden(self, _course: str, username: str) -> bool:
        return self.students[username].final_grade_override is not None

    def get_stored_user_by_username(self, username: str) -> StudentCourseScores:
        return self.students[username]

    def override_grade(self, _course: str, username: str, grade: int) -> None:
        self.students[username].final_grade_override = grade

    def clear_grade_override(self, _course: str, username: str) -> None:
        self.students[username].final_grade_override = None


def create_fixture() -> CustomFlask:
    app = CustomFlask("manytask")
    app.secret_key = "localhost-fixture-only"
    app.config.from_prefixed_env(prefix="MANYTASK")
    app.app_config = SimpleNamespace(rms="mock")  # type: ignore[assignment]
    app.storage_api = Storage()  # type: ignore[assignment]
    app.auth_api = Mock(check_user_is_authenticated=Mock(return_value=True))
    app.auth_api.get_authenticated_user.side_effect = lambda token: AuthenticatedUser(ROLES[token], token)
    app.oauth = Mock()
    app.rms_api = MockRmsApi("https://rms.invalid")
    app.rms_api.check_project_exists = Mock(return_value=True)
    app.rms_api.check_user_has_repo_access = Mock(return_value=True)
    app.manytask_version = "browser-fixture"
    csrf = CSRFProtect(app)
    csrf.exempt(api.bp)
    app.register_blueprint(api.bp)
    app.register_blueprint(api.namespace_bp)
    app.register_blueprint(web.root_bp)
    app.register_blueprint(web.course_bp)
    app.register_blueprint(web.instance_admin_bp)

    @app.get("/__fixture/session/<role>")
    def sign_in(role: str) -> tuple[str, int]:
        if role not in ROLES:
            abort(404)
        uid = ROLES[role]
        session.clear()
        session["auth"] = set_oauth_session(AuthenticatedUser(uid, role), {"access_token": role, "refresh_token": role})
        session["rms"] = set_rms_session(ClientProfile(rms_id=str(uid), username=role))
        session["manytask"] = set_manytask_session(user_id=uid, username=role)
        return "", 204

    return app


if __name__ == "__main__":
    create_fixture().run(host="127.0.0.1", port=int(os.environ.get("MANYTASK_FIXTURE_PORT", "8187")))
