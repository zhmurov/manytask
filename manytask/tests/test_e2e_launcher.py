"""Regression checks for credentials crossing the isolated e2e launcher boundary."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml
from e2e import run


@pytest.fixture()
def stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> run.Stack:
    monkeypatch.setattr(run, "COMPONENT", tmp_path)
    result = run.Stack("unix:///test-only/docker.sock")
    result.gitlab_ip = "172.28.1.254"
    result.gitlab_url = "http://172.28.1.254:8929"
    result.registry = "172.28.1.254:5050"
    return result


def test_saved_compose_contains_references_without_credentials(stack: run.Stack) -> None:
    config = stack.configuration()
    content = yaml.safe_dump(config)

    assert stack.password not in content
    assert stack.course_token not in content
    assert config["services"]["postgres"]["environment"]["POSTGRES_PASSWORD"] == "${E2E_STACK_PASSWORD}"
    assert config["services"]["manytask"]["environment"]["GITLAB_ADMIN_TOKEN"] == "${E2E_GITLAB_ADMIN_TOKEN:-}"
    assert "env_file" not in config["services"]["manytask"]


def test_bootstrap_keeps_credentials_out_of_artifacts(stack: run.Stack, monkeypatch: pytest.MonkeyPatch) -> None:
    credentials = {"admin_token": "fixture-pat", "client_id": "fixture-id", "client_secret": "fixture-oauth-secret"}
    monkeypatch.setattr(stack, "exec", Mock(return_value=json.dumps(credentials)))

    stack.bootstrap()

    assert stack.credentials["admin_token"] == credentials["admin_token"]
    assert stack.environment["E2E_GITLAB_CLIENT_SECRET"] == credentials["client_secret"]
    assert stack.environment["E2E_STACK_PASSWORD"] == stack.password
    assert not list(stack.directory.iterdir())
    message = " ".join([stack.password, stack.course_token, *credentials.values()])
    assert all(
        value not in stack.sanitized(message) for value in [stack.password, stack.course_token, *credentials.values()]
    )


def test_commands_receive_private_environment(stack: run.Stack, monkeypatch: pytest.MonkeyPatch) -> None:
    execute = Mock(return_value="ready")
    monkeypatch.setattr(run, "command", execute)

    assert stack.command(["docker", "compose", "up"]) == "ready"

    assert execute.call_args.kwargs["env"] is stack.environment


def test_refuse_daemon_with_existing_containers(stack: run.Stack, monkeypatch: pytest.MonkeyPatch) -> None:
    docker = Mock(return_value="existing-container")
    monkeypatch.setattr(stack, "command", docker)

    with pytest.raises(RuntimeError, match="dedicated daemon"):
        stack.prepare()

    docker.assert_called_once_with(stack.docker + ["ps", "-aq"])
    assert not stack.network_created


@pytest.mark.parametrize("job_type", [".docker", ".buildkit"])
def test_runner_matches_template_requirements(
    stack: run.Stack, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, job_type: str
) -> None:
    monkeypatch.setattr(run, "REPOSITORY", tmp_path)
    template = tmp_path / "course-template"
    template.mkdir()
    (template / ".releaser-ci.yml").write_text(yaml.safe_dump({job_type: {}}))
    execute = Mock()
    monkeypatch.setattr(stack, "exec", execute)

    stack.register_runner("fixture-runner-token")

    service, args = execute.call_args.args
    assert service == "runner"
    socket = "/var/run/docker.sock:/var/run/docker.sock"
    if job_type == ".buildkit":
        assert socket not in args
        assert "--docker-volumes" not in args
        assert "seccomp:unconfined" in args
        assert "apparmor:unconfined" in args
    else:
        assert args[args.index("--docker-volumes") + 1] == socket
        assert "--docker-security-opt" not in args


@pytest.mark.parametrize("host", ["", " "])
def test_launcher_rejects_an_empty_docker_host(
    host: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.argv", ["run.py", "--docker-host", host])
    create_stack = Mock()
    monkeypatch.setattr(run, "Stack", create_stack)

    with pytest.raises(SystemExit, match="2"):
        run.main()

    create_stack.assert_not_called()
    assert "must explicitly identify the dedicated Docker daemon" in capsys.readouterr().err
