from datetime import datetime, timedelta
from http import HTTPStatus

import pytest
from werkzeug.exceptions import HTTPException

from manytask.api import _process_score
from manytask.config import ManytaskDeadlinesType, ManytaskGroupConfig, ManytaskTaskConfig

START = datetime(2025, 9, 1)
TASK_SCORE = 100


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        pytest.param(None, None, id="default"),
        pytest.param("75", 75, id="integer-points"),
        pytest.param("0.8", 80, id="fraction"),
        pytest.param("0", 0, id="zero"),
        pytest.param("-0.5", 0, id="clamped-negative-fraction"),
        pytest.param("-42", -42, id="negative-points"),
    ],
)
def test_parse_score(reported: str | None, expected: int | None) -> None:
    form_data = {} if reported is None else {"score": reported}
    assert _process_score(form_data, TASK_SCORE) == expected


@pytest.mark.parametrize("reported", ["2.5", "invalid"], ids=["above-limit", "invalid-format"])
def test_reject_score(reported: str) -> None:
    with pytest.raises(HTTPException) as exc_info:
        _process_score({"score": reported}, TASK_SCORE)
    assert exc_info.value.code == HTTPStatus.BAD_REQUEST


@pytest.fixture
def scheduled_group() -> ManytaskGroupConfig:
    return ManytaskGroupConfig(
        group="test",
        enabled=True,
        start=START,
        end=START + timedelta(days=10),
        steps={1.0: timedelta(days=2), 0.5: START + timedelta(days=4), 0.25: START + timedelta(days=8)},
        tasks=[ManytaskTaskConfig(task="add", score=TASK_SCORE)],
    )


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        pytest.param(timedelta(days=days), multiplier, id=f"day-{days}")
        for days, multiplier in enumerate((1, 1, 1, 0.75, 0.5, 0.4375, 0.375, 0.3125, 0.25, 0.25))
    ]
    + [
        pytest.param(timedelta(days=2, hours=9, minutes=36), 0.9, id="inside-first-step"),
        pytest.param(timedelta(days=10, seconds=-1), 0.25, id="before-end"),
        pytest.param(timedelta(days=10, seconds=1), 0, id="after-end"),
    ],
)
def test_interpolated_deadline(scheduled_group: ManytaskGroupConfig, elapsed: timedelta, expected: float) -> None:
    assert scheduled_group.get_current_percent_multiplier(START + elapsed, ManytaskDeadlinesType.INTERPOLATE) == (
        pytest.approx(expected)
    )


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        pytest.param(timedelta(days=days), multiplier, id=f"day-{days}")
        for days, multiplier in enumerate((1, 1, 1, 1, 1, 0.5, 0.5, 0.5, 0.5, 0.25))
        if days not in {4, 8}
    ]
    + [
        pytest.param(timedelta(days=4, seconds=-1), 1, id="before-half-score"),
        pytest.param(timedelta(days=4, seconds=1), 0.5, id="after-half-score"),
        pytest.param(timedelta(days=8, seconds=-1), 0.5, id="before-quarter-score"),
        pytest.param(timedelta(days=8, seconds=1), 0.25, id="after-quarter-score"),
        pytest.param(timedelta(days=10, seconds=-1), 0.25, id="before-end"),
        pytest.param(timedelta(days=10, seconds=1), 0, id="after-end"),
    ],
)
def test_hard_deadline(scheduled_group: ManytaskGroupConfig, elapsed: timedelta, expected: float) -> None:
    assert scheduled_group.get_current_percent_multiplier(START + elapsed, ManytaskDeadlinesType.HARD) == (
        pytest.approx(expected)
    )
