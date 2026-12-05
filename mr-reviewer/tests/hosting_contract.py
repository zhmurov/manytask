"""Provider-independent assertions for the reviewer hosting boundary."""

from dataclasses import dataclass

from app.hosting import HostingAdapter, MergeRequest


@dataclass(frozen=True)
class ReviewReadCase:
    adapter: HostingAdapter
    merge_request: MergeRequest


class HostingReadContract:
    async def test_returns_normalized_changes(self, review_read_case: ReviewReadCase) -> None:
        case = review_read_case
        changes = await case.adapter.get_changes(case.merge_request)

        assert len(changes) == 2
        assert changes[0].old_path == changes[0].new_path == "src/main.py"
        assert changes[0].diff == "@@ -1 +1 @@\n-old\n+new\n"
        assert changes[1].old_path == "README.md"
        assert changes[1].new_path == "docs/README.md"
        assert changes[1].renamed_file is True

    async def test_returns_successful_pipeline(self, review_read_case: ReviewReadCase) -> None:
        case = review_read_case
        pipeline = await case.adapter.get_pipeline_status(case.merge_request)

        assert pipeline.id == 9001
        assert pipeline.state == "success"
        assert pipeline.sha == "deadbeef"

    async def test_returns_normalized_comments(self, review_read_case: ReviewReadCase) -> None:
        case = review_read_case
        comments = await case.adapter.get_comments(case.merge_request)

        assert [comment.id for comment in comments] == [100, 101]
        assert [comment.author_username for comment in comments] == ["alice", "bob"]
        assert comments[0].created_at.year == 2026
