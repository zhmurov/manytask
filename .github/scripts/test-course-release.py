"""Release integration checks with disposable Git repositories and fake registry and API writes."""

import io
import os
import shutil
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

TEMPLATE = Path(__file__).resolve().parents[2] / "course-template"
sys.path.insert(0, str(TEMPLATE / ".manytask-release"))

import release  # noqa: E402
from manifest import ReleaseManifest, commit_at, git, record  # noqa: E402


class ReleaseTest(unittest.TestCase):
    def setUp(self) -> None:
        workspace = Path(self.enterContext(tempfile.TemporaryDirectory()))
        private = workspace / "private"
        public = workspace / "public"
        self.origin = workspace / "origin"
        shutil.copytree(
            TEMPLATE, private, ignore=shutil.ignore_patterns("__pycache__", ".*_cache", ".venv")
        )
        for repo in (private, public):
            repo.mkdir(exist_ok=True)
            git(repo, "init", "-q")
            git(repo, "config", "user.name", "Release Fixture")
            git(repo, "config", "user.email", "release@example.org")
        git(private, "add", ".")
        git(private, "commit", "-qm", "Course fixture")
        self.origin.mkdir()
        git(self.origin, "init", "--bare", "-q")
        git(public, "remote", "add", "origin", str(self.origin))
        self.args = Namespace(
            private_repo=private,
            private_ref="HEAD",
            provider="gitlab",
            task_cutoff="2026-06-01T10:00:00+00:00",
            public_repo=public,
            public_base=None,
            public_remote="origin",
            public_branch="main",
            api_base="https://manytask.example.org/api/sandbox",
            image_tag="latest",
            grade_image=f"registry.example.org/course/grader@sha256:{'0' * 64}",
            state_dir=workspace / "state",
        )

    def staged_manifest(self) -> ReleaseManifest:
        with redirect_stdout(io.StringIO()) as staged:
            release.stage_public(self.args)
        self.args.public_ref = staged.getvalue().split()[-1]
        return record(self.args)

    def test_resume_after_api_error_reuses_published_image_and_assignments(self) -> None:
        manifest = self.staged_manifest()
        self.assertEqual(self.staged_manifest(), manifest)
        paths = git(self.args.public_repo, "ls-tree", "-r", "--name-only", manifest.public_commit)
        self.assertIn(b"python/add/add.py", paths)
        self.assertNotIn(b"test_private", paths)
        state_path = self.args.state_dir / f"{manifest.release_id}.json"
        self.args.confirm = manifest.release_id
        with patch.object(release, "check_grade_image"), release.locked_state(state_path) as state:
            release.preview(self.args, manifest, state_path, state)

        digest = manifest.grade_image.rsplit("@", 1)[1]
        with (
            patch.dict(os.environ, {"MANYTASK_TOKEN": "fixture-value"}),
            patch.object(release, "promote_image") as promote,
            patch.object(release, "output", return_value=f'{{"Digest": "{digest}"}}'),
            patch.object(
                release, "upload_config", side_effect=[ValueError("temporary API failure"), None]
            ) as upload,
        ):
            with release.locked_state(state_path) as state:
                with self.assertRaisesRegex(ValueError, "temporary API failure"):
                    release.apply(self.args, manifest, state_path, state)
            with release.locked_state(state_path) as state:
                self.assertEqual(state["steps"], ["image", "public"])
                release.apply(self.args, manifest, state_path, state)
            promote.assert_called_once()
            self.assertEqual(upload.call_count, 2)
        self.assertEqual(commit_at(self.origin, "refs/heads/main"), manifest.public_commit)
        with release.locked_state(state_path) as state:
            self.assertEqual(state["steps"], ["image", "public", "config"])

    def test_sourcecraft_dispatcher_and_cutoff(self) -> None:
        self.args.provider = "sourcecraft"
        self.args.task_cutoff = "2025-01-01T00:00:00Z"
        manifest = self.staged_manifest()
        paths = git(
            self.args.public_repo, "ls-tree", "-r", "--name-only", manifest.public_commit
        ).splitlines()
        self.assertIn(b".sourcecraft/ci.yaml", paths)
        self.assertNotIn(b".gitlab-ci.yml", paths)
        self.assertFalse(any(path.startswith(b"python/add/") for path in paths))

    def test_rollback_restores_the_selected_tree_without_rewriting_history(self) -> None:
        selected = self.staged_manifest()
        public_repo = self.args.public_repo
        git(public_repo, "push", "origin", f"{selected.public_commit}:refs/heads/main")

        config = self.args.private_repo / ".manytask.yml"
        config.write_text(config.read_text().replace("score: 100", "score: 125", 1))
        statement = self.args.private_repo / "README.md"
        statement.write_text(statement.read_text() + "\nA changed assignment.\n")
        git(self.args.private_repo, "commit", "-qam", "Update the course")
        self.args.public_base = selected.public_commit
        current = self.staged_manifest()
        git(public_repo, "push", "origin", f"{current.public_commit}:refs/heads/main")
        with patch.object(release, "check_grade_image"), patch.object(release, "verify_live_image"):
            operation = release.preview_rollback(self.args, selected, current)

        self.args.confirm = operation
        state_path = self.args.state_dir / f"{operation}.json"
        with (
            patch.dict(os.environ, {"MANYTASK_TOKEN": "fixture-value"}),
            patch.object(release, "promote_image") as promote,
            patch.object(release, "upload_config") as upload,
            release.locked_state(state_path) as state,
        ):
            release.apply(self.args, selected, state_path, state)
            self.assertEqual(promote.call_args.args[0], selected)
            self.assertEqual(
                upload.call_args.args[0], selected.verify_config(self.args.private_repo)
            )

        published = commit_at(self.origin, "refs/heads/main")
        self.assertNotEqual(published, selected.public_commit)
        self.assertEqual(commit_at(self.origin, f"{published}^"), current.public_commit)
        self.assertEqual(
            git(self.origin, "rev-parse", f"{published}^{{tree}}"),
            git(public_repo, "rev-parse", f"{selected.public_commit}^{{tree}}"),
        )
        self.assertEqual(
            release.changed_tasks(
                current.verify_config(self.args.private_repo),
                selected.verify_config(self.args.private_repo),
            ),
            ["add: restore score, deadline or task settings"],
        )
        with redirect_stdout(io.StringIO()) as history:
            release.print_history(self.args.state_dir, "sandbox")
        self.assertIn('"operation": "rollback"', history.getvalue())
        self.assertIn(selected.release_id, history.getvalue())


if __name__ == "__main__":
    unittest.main()
