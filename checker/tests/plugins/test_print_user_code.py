from pathlib import Path

import pytest
from requests_mock import Mocker

from checker.exceptions import PluginExecutionFailed
from checker.plugins import load_plugins
from checker.plugins.print_user_code import PrintTaskFilesPlugin


@pytest.fixture
def review_args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    for variable in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
        monkeypatch.delenv(variable, raising=False)

    student_root = tmp_path / "student"
    reference_root = tmp_path / "reference"
    (student_root / "task").mkdir(parents=True)
    (reference_root / "task").mkdir(parents=True)
    (student_root / "task" / "solution.py").write_text("student_solution = 1")
    (reference_root / "task" / "README.md").write_text("Task instructions")
    (reference_root / "task" / "solution.py").write_text("reference_solution = 1")
    return {
        "student_root": str(student_root),
        "reference_root": str(reference_root),
        "task_path": "task",
    }


@pytest.mark.parametrize("base_path", ["/v1/", "/v1/chat/completions"])
def test_review_uses_api_environment(
    base_path: str,
    review_args: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    requests_mock: Mocker,
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", f"https://llm.example{base_path}")
    monkeypatch.setenv("LLM_API_KEY", "test-token")
    monkeypatch.setenv("LLM_MODEL", "qwen3.5-2b")
    api = requests_mock.post(
        "https://llm.example/v1/chat/completions",
        json={"choices": [{"message": {"content": " Feedback "}}]},
    )

    plugin = load_plugins()["LLM Review"]()
    result = plugin.run(review_args)

    assert result.output == "Feedback"
    assert api.call_count == 1
    assert api.last_request.headers["Authorization"] == "Bearer test-token"
    payload = api.last_request.json()
    assert payload["model"] == "qwen3.5-2b"
    assert payload["stream"] is False
    prompt = payload["messages"][0]["content"]
    assert "Task instructions" in prompt
    assert "student_solution" in prompt
    assert "reference_solution" not in prompt
    assert "test-token" not in prompt


def test_review_keeps_ollama_support(
    review_args: dict[str, str], requests_mock: Mocker
) -> None:
    ollama_url = "http://ollama.example/api/chat"
    api = requests_mock.post(ollama_url, json={"message": {"content": "Feedback"}})

    result = PrintTaskFilesPlugin().run(
        {**review_args, "ollama_url": ollama_url, "model": "qwen3:8b"}
    )

    assert result.output == "Feedback"
    assert "Authorization" not in api.last_request.headers
    payload = api.last_request.json()
    assert payload["model"] == "qwen3:8b"
    assert "reference_solution" in payload["messages"][0]["content"]


def test_review_rejects_partial_api_configuration(
    review_args: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example/v1")

    with pytest.raises(PluginExecutionFailed, match="Set LLM_BASE_URL"):
        PrintTaskFilesPlugin().run(review_args)


def test_review_error_only_reports_http_status(
    review_args: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    requests_mock: Mocker,
) -> None:
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.example/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-token")
    monkeypatch.setenv("LLM_MODEL", "qwen3.5-2b")
    requests_mock.post(
        "https://llm.example/v1/chat/completions", status_code=401, text="test-token"
    )

    with pytest.raises(PluginExecutionFailed, match="HTTP 401") as error:
        PrintTaskFilesPlugin().run(review_args)

    assert error.value.output == "LLM API returned HTTP 401"
