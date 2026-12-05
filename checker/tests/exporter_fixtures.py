from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from checker.configs import CheckerExportConfig, CheckerStructureConfig, ManytaskConfig
from checker.course import Course
from checker.exporter import Exporter

T_GENERATE_FILE_STRUCTURE = Callable[[dict[str, Any], Path | None], Path]


def assert_files_in_folder(folder: Path, expected_files: list[str]) -> None:
    # check if all expected files are in folder
    for file in expected_files:
        assert (folder / file).exists(), f"File {file} not found in {folder}"
    # check no other files are in folder
    for file in folder.glob("**/*"):
        if file.is_dir():
            continue
        assert str(file.relative_to(folder)) in expected_files, (
            f"File {file.relative_to(folder)} not expected"
        )


class ExporterTree:
    @pytest.fixture()
    def simple_deadlines(self) -> ManytaskConfig:
        return ManytaskConfig(
            version=1,
            settings={
                "course_name": "test",
                "gitlab_base_url": "https://google.com",
                "public_repo": "public",
                "students_group": "students",
            },
            ui={"task_url_template": "https://example.com/$GROUP_NAME/$TASK_NAME"},
            deadlines={
                "timezone": "Europe/Berlin",
                "schedule": [
                    {
                        "group": "no_folder_group",
                        "enabled": True,
                        "start": "2021-01-01 00:00:00",
                        "end": "200d",
                        "tasks": [
                            {"task": "task1", "score": 1},
                            {"task": "task2", "score": 1},
                        ],
                    },
                ],
            },
        )

    @pytest.fixture()
    def simple_structure(self) -> CheckerStructureConfig:
        return CheckerStructureConfig(
            ignore_patterns=[".ignore_me"],
            private_patterns=[".*", "public_file.py"],
            public_patterns=["public*"],
        )

    @pytest.fixture()
    def simple_export_config(self) -> CheckerExportConfig:
        return CheckerExportConfig(
            destination="https://example.com",
            templates="search_or_create",
        )

    @pytest.fixture()
    def simple_private_folder(
        self, tmpdir: Path, generate_file_structure: T_GENERATE_FILE_STRUCTURE
    ) -> Path:
        layout = {
            "task1": {
                ".task.yml": "version: 1\nstructure:\n    ignore_patterns: [extra_ignore_me]\n",
                "test.txt": "Some SOLUTION BEGIN\nHello\nSOLUTION END\n",
                "public_file.py": "print('Hello')\n",
                "extra_ignore_me": "",
            },
            "task2": {
                ".task.yml": "",
                "test.txt": "Some",
                "test.txt.template": "Will replace the file",
                ".private.file": "private\n",
            },
            ".ignore_me": "",
            "just_file": "hey",
            ".private.file": "private\n",
            "public_folder": {"file_in_public_folder": "file"},
            "public_file.py": "print('Hello')\n",
        }
        generate_file_structure(layout, Path(tmpdir / "repository"))
        return Path(tmpdir / "repository")

    @pytest.fixture()
    def simple_student_folder(
        self, tmpdir: Path, generate_file_structure: T_GENERATE_FILE_STRUCTURE
    ) -> Path:
        layout = {
            "task1": {
                "test.txt": "Some Changes",
                "public_file.py": "print('Hello LOL this too')\n",
            },
            "task2": {"test.txt": "Student changed it"},
            "just_file": "hey",
            "public_folder": {"file_in_public_folder": "try to change"},
            "public_file.py": "print('Hello')\n",
        }
        generate_file_structure(layout, Path(tmpdir / "student"))
        return Path(tmpdir / "student")

    @pytest.fixture()
    def simple_export_folder(self, tmpdir: Path) -> Path:
        return Path(tmpdir / "export")

    @pytest.fixture()
    def simple_exporter(
        self,
        tmpdir: Path,
        simple_private_folder: Path,
        simple_student_folder: Path,
        simple_deadlines: ManytaskConfig,
        simple_structure: CheckerStructureConfig,
        simple_export_config: CheckerExportConfig,
    ) -> Exporter:
        course = Course(
            manytask_config=simple_deadlines,
            repository_root=simple_student_folder,
            reference_root=simple_private_folder,
        )
        return Exporter(
            course,
            simple_structure,
            simple_export_config,
        )
