"""Record immutable inputs and outputs of a course release on either provider."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import yaml


CONFIG_PATH = ".manytask.yml"
COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
IMAGE = re.compile(r"[a-z0-9][a-z0-9.:/_-]*@sha256:[0-9a-f]{64}")


def git(repo: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(repo), *args])


def commit_at(repo: Path, ref: str) -> str:
    return git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").decode().strip()


def cutoff_at(value: str) -> str:
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None:
        raise ValueError("The task selection time must include a time zone")
    return timestamp.astimezone(timezone.utc).isoformat()


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def write_json(path: Path, value: object, *, replace: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(value, output, ensure_ascii=False, indent=2, sort_keys=True)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
            if replace:
                temporary.replace(path)
            else:
                os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class ReleaseManifest:
    provider: str
    course_name: str
    private_commit: str
    config_version: int
    config_sha256: str
    task_cutoff: str
    grade_image: str
    public_commit: str
    schema_version: int = 1

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ValueError("Unsupported release manifest schema")
        if self.provider not in {"gitlab", "sourcecraft"}:
            raise ValueError("Unknown course repository provider")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", self.course_name):
            raise ValueError("Invalid course name")
        if not all(COMMIT.fullmatch(commit) for commit in (self.private_commit, self.public_commit)):
            raise ValueError("Release commits must have complete lowercase Git object IDs")
        if type(self.config_version) is not int or self.config_version < 1:
            raise ValueError("Invalid course configuration version")
        if not re.fullmatch(r"[0-9a-f]{64}", self.config_sha256):
            raise ValueError("The config checksum must be a SHA-256 digest")
        cutoff_at(self.task_cutoff)
        if not IMAGE.fullmatch(self.grade_image):
            raise ValueError("The grading image must be an image repository pinned by its registry digest")

    @property
    def release_id(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode())

    def save(self, path: Path) -> None:
        write_json(path, asdict(self))

    @classmethod
    def load(cls, path: Path) -> ReleaseManifest:
        return cls(**json.loads(path.read_text(encoding="utf-8")))

    def verify_config(self, private_repo: Path) -> bytes:
        config = git(private_repo, "show", f"{self.private_commit}:{CONFIG_PATH}")
        course_name, version = config_identity(config)
        if (course_name, version, sha256(config)) != (self.course_name, self.config_version, self.config_sha256):
            raise ValueError("The course configuration at the private commit differs from the release manifest")
        return config


def config_identity(config: bytes) -> tuple[str, int]:
    document = yaml.safe_load(config)
    return document["settings"]["course_name"], document["version"]


def record(args: argparse.Namespace) -> ReleaseManifest:
    private_commit = commit_at(args.private_repo, args.private_ref)
    config = git(args.private_repo, "show", f"{private_commit}:{CONFIG_PATH}")
    course_name, version = config_identity(config)
    return ReleaseManifest(
        provider=args.provider,
        course_name=course_name,
        private_commit=private_commit,
        config_version=version,
        config_sha256=sha256(config),
        task_cutoff=cutoff_at(args.task_cutoff),
        grade_image=args.grade_image,
        public_commit=commit_at(args.public_repo, args.public_ref),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("gitlab", "sourcecraft"), required=True)
    parser.add_argument("--private-repo", type=Path, default=Path("."))
    parser.add_argument("--private-ref", required=True)
    parser.add_argument("--public-repo", type=Path, required=True)
    parser.add_argument("--public-ref", required=True)
    parser.add_argument("--task-cutoff", required=True, help="Time used for task selection in ISO 8601 format")
    parser.add_argument("--grade-image", required=True, help="Registry image reference with its sha256 digest")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = record(args)
        manifest.save(args.output)
    except (KeyError, OSError, TypeError, ValueError, subprocess.CalledProcessError, yaml.YAMLError) as exc:
        parser.exit(1, f"Could not record release: {exc}\n")
    print(manifest.release_id)


if __name__ == "__main__":
    main()
