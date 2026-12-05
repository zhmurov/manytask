"""Provider-independent assertions for the web repository boundary."""

from dataclasses import dataclass

import pytest

from manytask.abstract import RmsApi


@dataclass(frozen=True)
class ProjectLookup:
    api: RmsApi
    name: str
    group: str
    exists: bool


class RepositoryLookupContract:
    @pytest.mark.parametrize("project_lookup", [True, False], ids=["existing", "missing"], indirect=True)
    def test_project_lookup_distinguishes_existing_and_missing(self, project_lookup: ProjectLookup) -> None:
        assert (
            project_lookup.api.check_project_exists(project_lookup.name, project_lookup.group) is project_lookup.exists
        )
