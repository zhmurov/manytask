from __future__ import annotations

from pathlib import Path

import git
import pytest

from checker.configs import CheckerSubConfig, CheckerTestingConfig
from checker.course import Course, FileSystemTask
from tests.conftest import GitTaskTree, commit_task_tree


@pytest.fixture
def core_course(git_task_tree: GitTaskTree) -> tuple[Course, git.Repo, Path]:
    names = ("one", "two")
    course, repository, folder = git_task_tree("shared", names)
    # The core also accepts resolved records from either config adapter.
    course.potential_tasks = {
        name: FileSystemTask(name, "shared", CheckerSubConfig.default())
        for name in names
    }
    return course, repository, folder


def _detect(course: Course, patterns: dict[str, list[str] | None] | None) -> list[str]:
    return [
        task.name
        for task in course.detect_changes(
            CheckerTestingConfig.ChangesDetectionType.LAST_COMMIT_CHANGES,
            task_patterns=patterns,
        )
    ]


@pytest.mark.parametrize(
    "pattern, changed_file, expected",
    [
        ("one.cpp", "one.cpp", ["one"]),
        ("one.cpp", "two.cpp", ["two"]),
        ("one.cpp", "common.cpp", ["one", "two"]),
        ("one.cpp", "readme.md", []),
        ("one.cpp", "nested/one.cpp", []),
        ("**/one.cpp", "one.cpp", ["one"]),
        ("**/one.cpp", "src/nested/one.cpp", ["one"]),
        ("src/*.cpp", "src/one.cpp", ["one"]),
        ("src/*.cpp", "src/nested/one.cpp", []),
        ("src", "src/nested/one.cpp", ["one"]),
        ("src/", "src", []),
        ("src/", "src/nested/one.cpp", ["one"]),
    ],
)
def test_detection_core_uses_supplied_task_patterns(
    core_course: tuple[Course, git.Repo, Path],
    pattern: str,
    changed_file: str,
    expected: list[str],
) -> None:
    course, repository, folder = core_course
    path = folder / changed_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("new submission")
    commit_task_tree(repository)

    assert (
        _detect(
            course, {"one": [pattern, "common.cpp"], "two": ["two.cpp", "common.cpp"]}
        )
        == expected
    )


@pytest.mark.parametrize("patterns", [None, {}, {"one": None}, {"one": []}])
def test_detection_core_without_patterns_keeps_folder_detection(
    core_course: tuple[Course, git.Repo, Path],
    patterns: dict[str, list[str] | None] | None,
) -> None:
    course, repository, folder = core_course
    (folder / "one.cpp").write_text("new submission")
    commit_task_tree(repository)

    assert _detect(course, patterns) == ["one", "two"]


def test_detection_core_matches_deleted_student_files(
    core_course: tuple[Course, git.Repo, Path],
) -> None:
    course, repository, folder = core_course
    (folder / "one.cpp").unlink()
    commit_task_tree(repository)

    assert _detect(course, {"one": ["one.cpp"], "two": ["two.cpp"]}) == ["one"]


def test_detection_core_keeps_single_task_folder_behavior(
    core_course: tuple[Course, git.Repo, Path],
) -> None:
    course, repository, folder = core_course
    course.potential_tasks.pop("two")
    (folder / "readme.md").write_text("updated statement")
    commit_task_tree(repository)

    assert _detect(course, {"one": ["one.cpp"]}) == ["one"]
