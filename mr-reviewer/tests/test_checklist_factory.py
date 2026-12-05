"""Unit tests for the checklist step factory."""

from __future__ import annotations

import pytest

from app.checklist.builtins import (
    FolderStructureStep,
    ForbiddenFilesStep,
    PipelinePassedStep,
)
from app.checklist.factory import build_check_step
from app.models import ChecklistStepUnion
from app.models import (
    FolderStructureStep as FolderStructureConfig,
)
from app.models import (
    ForbiddenFilesStep as ForbiddenFilesConfig,
)
from app.models import (
    PipelinePassedStep as PipelinePassedConfig,
)
from app.models import (
    RunStep as RunStepConfig,
)
from tests._fakes import FakeHostingAdapter


class TestBuildCheckStep:
    @pytest.mark.parametrize(
        ("configuration", "expected_step"),
        [
            pytest.param(PipelinePassedConfig(), PipelinePassedStep, id="pipeline"),
            pytest.param(ForbiddenFilesConfig(extensions=[".pyc"]), ForbiddenFilesStep, id="forbidden-files"),
            pytest.param(FolderStructureConfig(required_path="tasks/foo"), FolderStructureStep, id="folder-structure"),
        ],
    )
    def test_selects_configured_step(
        self,
        fake_hosting_adapter: FakeHostingAdapter,
        configuration: ChecklistStepUnion,
        expected_step: type[PipelinePassedStep] | type[ForbiddenFilesStep] | type[FolderStructureStep],
    ) -> None:
        step = build_check_step(configuration, hosting=fake_hosting_adapter, sandbox=None)
        assert isinstance(step, expected_step)

    def test_run_without_sandbox_raises(self, fake_hosting_adapter: "FakeHostingAdapter") -> None:
        with pytest.raises(ValueError, match="run: step requires a RunSandbox"):
            build_check_step(
                RunStepConfig(command="echo hi"),
                hosting=fake_hosting_adapter,
                sandbox=None,
            )
