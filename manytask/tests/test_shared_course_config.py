"""A course file goes through the independent web and checker config readers."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import yaml
from pydantic import ValidationError

from checker.configs import ManytaskConfig as CheckerConfig
from checker.exceptions import BadConfig
from manytask.config import ManytaskConfig as WebConfig

CONFIG_PATH = Path(__file__).parent / "fixtures" / "course_config" / "shared.yml"
TIMEZONE = ZoneInfo("Europe/Moscow")
START = datetime(2026, 1, 10, 9, tzinfo=TIMEZONE)
FIRST_DEADLINE = datetime(2026, 1, 12, 9, tzinfo=TIMEZONE)
FINAL_DEADLINE = datetime(2026, 1, 20, 9, tzinfo=TIMEZONE)
TASKS = [("exercise", 100, 40, True, True), ("extra", 10, 0, False, False)]
SUBMISSION_LIMIT = 3
SUBMISSION_PENALTY = 0.1


def test_common_course_config_has_same_meaning_for_web_and_checker() -> None:
    web = WebConfig.model_validate(yaml.safe_load(CONFIG_PATH.read_text()))
    checker = CheckerConfig.from_yaml(CONFIG_PATH)
    for config in (web, checker):
        assert config.deadlines.deadlines.value == "hard"
        assert config.deadlines.timezone == TIMEZONE.key
        assert config.deadlines.max_submissions == SUBMISSION_LIMIT
        assert config.deadlines.submission_penalty == SUBMISSION_PENALTY
        assert config.ui.task_url_template == "https://gitlab.example.test/$GROUP_NAME/$TASK_NAME"

        group = config.deadlines.schedule[0]
        assert group.name == "exercise"
        assert group.start == START
        assert group.steps == {0.5: FIRST_DEADLINE}
        assert group.end == timedelta(days=10)
        assert [(task.name, task.score, task.min_score, task.is_large, task.enabled) for task in group.tasks] == TASKS

    web_group = web.deadlines.schedule[0]
    checker_group = checker.deadlines.schedule[0]
    assert web_group.get_percents_before_deadline() == [(FIRST_DEADLINE, 1), (FINAL_DEADLINE, 0.5)]
    assert checker_group.get_percents_before_deadline() == {1: FIRST_DEADLINE, 0.5: FINAL_DEADLINE}


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("unsupported-version", "Only version 1"),
        ("unknown-timezone", "No time zone found"),
        ("same-task-name", "Task names should be unique"),
        ("same-group-name", "Group names should be unique"),
        ("end-before-start", "should be after the start"),
    ],
)
def test_both_readers_reject_the_same_invalid_inputs(tmp_path: Path, case: str, message: str) -> None:
    data: dict[str, Any] = yaml.safe_load(CONFIG_PATH.read_text())
    deadlines = data["deadlines"]
    group = deadlines["schedule"][0]
    if case == "unsupported-version":
        data["version"] = 2
    elif case == "unknown-timezone":
        deadlines["timezone"] = "Example/Nowhere"
    elif case == "same-task-name":
        group["tasks"][1]["task"] = group["tasks"][0]["task"]
    elif case == "same-group-name":
        deadlines["schedule"].append({**group, "tasks": []})
    elif case == "end-before-start":
        group["end"] = "2026-01-09 09:00:00"
    fixture = tmp_path / "course.yml"
    fixture.write_text(yaml.safe_dump(data))

    with pytest.raises(ValidationError, match=message):
        WebConfig.model_validate(yaml.safe_load(fixture.read_text()))
    with pytest.raises(BadConfig, match=message):
        CheckerConfig.from_yaml(fixture)


def test_provider_settings_and_web_only_fields_have_independent_consumers() -> None:
    web = WebConfig.model_validate(yaml.safe_load(CONFIG_PATH.read_text()))
    checker = CheckerConfig.from_yaml(CONFIG_PATH)

    assert checker.settings.course_name == "config-contract"
    assert checker.settings.public_repo == "config-contract/public"
    assert checker.settings.students_group == "config-contract/students"
    assert web.status is not None
    assert web.status.value == "in_progress"
    assert web.rms is not None
    assert web.rms.ci_config_path == ".gitlab-ci.yml@config-contract/public"
    assert [group.name for group in web.deadlines.schedule] == ["exercise", "Bonus group"]
    assert [group.name for group in checker.deadlines.schedule] == ["exercise"]
