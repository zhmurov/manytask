"""Private reference and grading workspace filesystem contracts."""

from pathlib import Path

from checker.exporter import Exporter
from tests.exporter_fixtures import ExporterTree, assert_files_in_folder


class TestPrivateAndGradingExport(ExporterTree):
    def test_export_for_testing(
        self,
        tmpdir: Path,
        simple_exporter: Exporter,
        simple_private_folder: Path,
        simple_export_folder: Path,
    ) -> None:
        simple_exporter.export_for_testing(simple_export_folder)

        assert_files_in_folder(
            simple_export_folder.resolve(),
            [
                "task1/.task.yml",
                "task1/test.txt",
                "task1/public_file.py",
                "task2/.task.yml",
                "task2/test.txt",
                "task2/.private.file",
                ".private.file",
                "just_file",
                "public_folder/file_in_public_folder",
                "public_file.py",
            ],
        )
        # check templates was resolved if needed (non here)
        assert (simple_export_folder / "task1" / "test.txt").read_text(
            encoding="utf-8"
        ) == "Some Changes"
        assert (simple_export_folder / "task2" / "test.txt").read_text(
            encoding="utf-8"
        ) == "Student changed it"
        assert (simple_export_folder / "just_file").read_text(encoding="utf-8") == "hey"
        # overwritten to public tests
        assert (
            simple_export_folder / "public_folder" / "file_in_public_folder"
        ).read_text(encoding="utf-8") == "file"
        assert (simple_export_folder / "task1" / "public_file.py").read_text(
            encoding="utf-8"
        ) == "print('Hello')\n"

    def test_private_export_materializes_reference(
        self, simple_exporter: Exporter, simple_export_folder: Path
    ) -> None:
        simple_exporter.export_private(simple_export_folder)

        assert_files_in_folder(
            simple_export_folder,
            [
                "task1/.task.yml",
                "task1/test.txt",
                "task1/public_file.py",
                "task2/.task.yml",
                "task2/test.txt",
                "task2/.private.file",
                ".private.file",
                "just_file",
                "public_folder/file_in_public_folder",
                "public_file.py",
            ],
        )
        assert (
            simple_export_folder / "task1/test.txt"
        ).read_text() == "Some TODO: Your solution\n"
        assert (
            simple_export_folder / "task2/test.txt"
        ).read_text() == "Will replace the file"
        assert (simple_export_folder / "task2/.private.file").read_text() == "private\n"
        assert (
            simple_export_folder / "task1/public_file.py"
        ).read_text() == "print('Hello')\n"
