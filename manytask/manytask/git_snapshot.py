"""Fetch an exact Git object using a process-local repository read credential."""

import base64
import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .revision_snapshot import RevisionUnavailable

_FETCH_TIMEOUT = 30


@contextmanager
def provider_snapshot_repository(
    url: str,
    username: str,
    revision: str,
    read_token: str,
    *,
    verify_ssl: bool = True,
) -> Iterator[Path]:
    """Fetch one verified revision into a temporary bare repository."""
    credential = base64.b64encode(f"{username}:{read_token}".encode()).decode()
    config = {
        "http.extraHeader": f"Authorization: Basic {credential}",
        "http.followRedirects": "false",
        "http.sslVerify": str(verify_ssl).lower(),
        "credential.helper": "",
    }
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    git_env.update(GIT_CONFIG_COUNT=str(len(config)), GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1")
    for index, (key, value) in enumerate(config.items()):
        git_env[f"GIT_CONFIG_KEY_{index}"] = key
        git_env[f"GIT_CONFIG_VALUE_{index}"] = value

    with TemporaryDirectory(prefix="manytask-revision-") as directory:
        repository = Path(directory)
        try:
            subprocess.run(
                ["git", "-C", directory, "init", "--bare"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=_FETCH_TIMEOUT,
                env=git_env,
            )
            subprocess.run(
                ["git", "-C", directory, "fetch", "--depth=1", "--no-tags", "--", url, revision],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=_FETCH_TIMEOUT,
                env=git_env,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RevisionUnavailable("The repository provider could not supply the requested revision") from error
        yield repository
