"""Public exports contain published assignments and starter files."""

from pathlib import Path

import pytest

from checker.exporter import Exporter
from tests.exporter_fixtures import ExporterTree, assert_files_in_folder


class TestPublicExport(ExporterTree):
    def test_export_public(
        self,
        tmpdir: Path,
        simple_exporter: Exporter,
        simple_private_folder: Path,
        simple_export_folder: Path,
    ) -> None:
        simple_exporter.export_public(simple_export_folder, commit=False)

        assert_files_in_folder(
            simple_export_folder.resolve(),
            [
                "task1/test.txt",
                "task1/public_file.py",
                "task2/test.txt",
                "just_file",
                "public_folder/file_in_public_folder",
                "public_file.py",
            ],
        )
        # check templates was resolved if needed (all here)
        assert (simple_export_folder / "task1" / "test.txt").read_text(
            encoding="utf-8"
        ) == "Some TODO: Your solution\n"
        assert (simple_export_folder / "task2" / "test.txt").read_text(
            encoding="utf-8"
        ) == "Will replace the file"

    def test_export_public_does_not_commit_by_default(
        self,
        monkeypatch: pytest.MonkeyPatch,
        simple_exporter: Exporter,
        simple_export_folder: Path,
    ) -> None:
        called = False

        def commit_and_push(*args: object, **kwargs: object) -> None:
            nonlocal called
            called = True

        monkeypatch.setattr(simple_exporter, "_commit_and_push_repo", commit_and_push)

        simple_exporter.export_public(simple_export_folder)

        assert not called
