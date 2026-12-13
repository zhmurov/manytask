from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

import git
import pytest
import yaml

from checker.configs import CheckerTestingConfig
from checker.course import Course
from tests.conftest import GitTaskTree, commit_task_tree


TASK_NAMES = ("seq-read", "seq-write", "rnd-read", "rnd-write")


@pytest.fixture
def shared_course_factory(git_task_tree: GitTaskTree) -> SharedCourseFactory:
    def make_course(*, root_folder: bool = False) -> tuple[Course, git.Repo, Path]:
        return git_task_tree(
            "disk_measurement", TASK_NAMES, root_folder=root_folder, named_file=True
        )

    return make_course


class SharedCourseFactory(Protocol):
    def __call__(
        self, *, root_folder: bool = False
    ) -> tuple[Course, git.Repo, Path]: ...


def _detect(course: Course, defaults: dict[str, Any] | None = None) -> list[str]:
    return [
        task.name
        for task in course.detect_changes(
            CheckerTestingConfig.ChangesDetectionType.LAST_COMMIT_CHANGES,
            default_parameters=defaults,
        )
    ]


@pytest.mark.parametrize("root_folder", [False, True])
@pytest.mark.parametrize(
    "changed_file, expected",
    [
        ("seq-read.cpp", ["seq-read"]),
        ("common.cpp", list(TASK_NAMES)),
        ("readme.md", []),
        ("nested/seq-read.cpp", []),
    ],
)
def test_shared_folder_selection_uses_only_files_in_commit(
    shared_course_factory: SharedCourseFactory,
    root_folder: bool,
    changed_file: str,
    expected: list[str],
) -> None:
    course, repository, folder = shared_course_factory(root_folder=root_folder)
    path = folder / changed_file
    path.parent.mkdir(exist_ok=True)
    path.write_text("new submission")
    commit_task_tree(repository)

    assert _detect(course) == expected


def test_deleted_solution_selects_its_task(
    shared_course_factory: SharedCourseFactory,
) -> None:
    course, repository, folder = shared_course_factory()
    (folder / "seq-read.cpp").unlink()
    commit_task_tree(repository)

    assert _detect(course) == ["seq-read"]


@pytest.mark.parametrize(
    "pattern, changed_file, expected",
    [
        ("**/solution.cpp", "solution.cpp", ["seq-read"]),
        ("**/solution.cpp", "src/nested/solution.cpp", ["seq-read"]),
        ("src/*.cpp", "src/solution.cpp", ["seq-read"]),
        ("src/*.cpp", "src/nested/solution.cpp", []),
        ("src", "src/nested/solution.cpp", ["seq-read"]),
        ("src/", "src/nested/solution.cpp", ["seq-read"]),
        ("src/", "src", []),
        ("src/**", "src/nested/solution.cpp", ["seq-read"]),
    ],
)
def test_shared_folder_globs_match_from_task_root(
    shared_course_factory: SharedCourseFactory,
    pattern: str,
    changed_file: str,
    expected: list[str],
) -> None:
    course, repository, folder = shared_course_factory()
    course.potential_tasks["seq-read"].config.parameters.root["allow_change"] = [
        pattern
    ]
    path = folder / changed_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("new submission")
    commit_task_tree(repository)

    assert _detect(course) == expected


@pytest.mark.parametrize("scope", ["default", "group", "file"])
@pytest.mark.parametrize("parameter", ["allow_change", "check_on_change"])
def test_shared_folder_detection_inherits_patterns(
    shared_course_factory: SharedCourseFactory, scope: str, parameter: str
) -> None:
    course, repository, folder = shared_course_factory()
    path = folder / ".tasks.yml"
    config = yaml.safe_load(path.read_text())
    # Give siblings their own patterns so only seq-read matches the inherited list.
    if parameter == "check_on_change":
        for name in TASK_NAMES[1:]:
            config["tasks"][name]["parameters"][parameter] = [f"{name}.cpp"]
    else:
        config["tasks"]["seq-read"]["parameters"].pop(parameter)
    parameters = {parameter: ["inherited.cpp"]}
    defaults = None
    if scope == "default":
        defaults = parameters
    elif scope == "group":
        (folder / ".group.yml").write_text(
            yaml.safe_dump({"version": 1, "parameters": parameters})
        )
    else:
        config["parameters"] = parameters
    path.write_text(yaml.safe_dump(config))
    # Establish config before the submission; it is not part of the detected diff.
    commit_task_tree(repository, "Configure inherited patterns")
    course = Course(course.manytask_config, folder.parent)
    (folder / "inherited.cpp").write_text("new submission")
    commit_task_tree(repository)

    assert _detect(course, defaults) == ["seq-read"]


@pytest.mark.parametrize("patterns", [None, []])
def test_shared_task_without_patterns_keeps_folder_detection(
    shared_course_factory: SharedCourseFactory, patterns: list[str] | None
) -> None:
    course, repository, folder = shared_course_factory()
    course.potential_tasks["seq-write"].config.parameters.root["allow_change"] = (
        patterns
    )
    (folder / "seq-read.cpp").write_text("new submission")
    commit_task_tree(repository)

    assert _detect(course) == ["seq-read", "seq-write"]


@pytest.mark.parametrize("patterns, expected", [(None, ["seq-read"]), ([], [])])
def test_shared_folder_detection_distinguishes_null_and_empty_check_on_change(
    shared_course_factory: SharedCourseFactory, patterns: list[str] | None, expected: list[str]
) -> None:
    course, repository, folder = shared_course_factory()
    course.potential_tasks["seq-read"].config.parameters.root["check_on_change"] = (
        patterns
    )
    (folder / "seq-read.cpp").write_text("new submission")
    commit_task_tree(repository)

    assert _detect(course) == expected


@pytest.mark.parametrize("scope", ["default", "group"])
@pytest.mark.parametrize("parameter", ["allow_change", "check_on_change"])
def test_shared_folder_detection_rejects_inherited_sibling_patterns(
    shared_course_factory: SharedCourseFactory, scope: str, parameter: str
) -> None:
    course, repository, folder = shared_course_factory()
    path = folder / ".tasks.yml"
    config = yaml.safe_load(path.read_text())
    config["tasks"]["seq-read"].pop("parameters")
    path.write_text(yaml.safe_dump(config))
    parameters = {parameter: ["../sibling/*.cpp"]}
    if scope == "group":
        (folder / ".group.yml").write_text(
            yaml.safe_dump({"version": 1, "parameters": parameters})
        )
    commit_task_tree(repository)
    course = Course(course.manytask_config, folder.parent)

    with pytest.raises(ValueError, match=f"{parameter}.*inside the task folder"):
        _detect(course, parameters if scope == "default" else None)


def test_shared_folder_detection_includes_all_commits_since_base(
    shared_course_factory: SharedCourseFactory,
) -> None:
    course, repository, folder = shared_course_factory()
    course.base_ref = repository.head.commit.hexsha
    for name in ("seq-read", "rnd-write"):
        (folder / f"{name}.cpp").write_text("new submission")
        commit_task_tree(repository)

    assert _detect(course) == ["seq-read", "rnd-write"]


def test_single_task_folder_keeps_folder_detection(
    shared_course_factory: SharedCourseFactory,
) -> None:
    course, repository, folder = shared_course_factory()
    course.potential_tasks = {"seq-read": course.potential_tasks["seq-read"]}
    (folder / "readme.md").write_text("updated statement")
    commit_task_tree(repository)

    assert _detect(course) == ["seq-read"]
