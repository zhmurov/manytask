from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock

from manytask.revision_snapshot import package_revision
from manytask.submission_archive import ArchiveObjectMissing
from manytask.submission_contract import ArchiveObject, ArchiveState, ProviderPush, RegisteredPush, SubmissionArchive
from manytask.submission_reconciliation import ReconciliationStatus, reconcile_submissions
from tests.test_revision_snapshot import build_student_repo


def test_reconciliation_previews_and_repairs_under_original_identity(tmp_path: Path) -> None:
    repo, revision = build_student_repo(tmp_path)
    candidate = ProviderPush("gitlab", "event-abc", "repo-1", revision, None, "course", "user-1")
    storage = MagicMock()
    archive = MagicMock()
    opener = MagicMock(return_value=nullcontext(repo))
    snapshot = package_revision(repo, revision)
    metadata = ArchiveObject("snapshot-key", snapshot.sha256, len(snapshot.content), snapshot.manifest)

    storage.find_registered_push.return_value = None
    preview = list(reconcile_submissions(storage, archive, [candidate], opener))
    assert preview[0].status is ReconciliationStatus.MISSING_EVENT
    storage.register_submission_push.assert_not_called()
    archive.put.assert_not_called()
    opener.assert_not_called()

    push_id = 17
    storage.find_registered_push.return_value = RegisteredPush(
        push_id, candidate.provider, candidate.event_id, candidate.repository_id, revision, None, "course", "user-1"
    )
    storage.get_submission_archive.return_value = SubmissionArchive(push_id, revision, ArchiveState.READY, metadata)
    archive.get.side_effect = ArchiveObjectMissing("missing")
    preview = list(reconcile_submissions(storage, archive, [candidate], opener))
    assert preview[0].status is ReconciliationStatus.MISSING_ARCHIVE
    archive.put.assert_not_called()

    archive.get.side_effect = [ArchiveObjectMissing("missing"), snapshot.content]
    applied = list(reconcile_submissions(storage, archive, [candidate], opener, apply=True))
    assert applied[0].status is ReconciliationStatus.COMPLETE
    assert applied[0].push_id == push_id
    archive.put.assert_called_once_with(metadata.key, snapshot.content)
    storage.register_submission_push.assert_not_called()
