"""Stage, preview, and resume a course release from immutable references."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

import requests
import yaml

from manifest import (
    IMAGE,
    ReleaseManifest,
    commit_at,
    cutoff_at,
    git,
    sha256,
    write_json,
)


def run(*args: str, **kwargs: Any) -> None:
    subprocess.run(args, check=True, **kwargs)


def output(*args: str, **kwargs: Any) -> str:
    return subprocess.check_output(args, **kwargs).decode().strip()


def archive(repo: Path, commit: str, destination: Path) -> None:
    destination.mkdir()
    with tempfile.TemporaryFile() as tar:
        run("git", "-C", str(repo), "archive", commit, stdout=tar)
        tar.seek(0)
        with tarfile.open(fileobj=tar) as snapshot:
            snapshot.extractall(destination, filter="data")


@contextmanager
def locked_state(path: Path) -> Iterator[dict[str, Any]]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def export_tree(private: Path, public: Path, timestamp: str, provider: str, workspace: Path) -> str:
    exported = workspace / "public"
    run("checker", "export", "--timestamp", timestamp, str(private), str(exported))
    if provider == "sourcecraft":
        (exported / ".gitlab-ci.yml").unlink(missing_ok=True)
        dispatcher = exported / ".sourcecraft" / "ci.yaml"
        dispatcher.parent.mkdir()
        shutil.copyfile(private / ".sourcecraft.public" / "ci.yaml", dispatcher)

    gitdir = git(public, "rev-parse", "--absolute-git-dir").decode().strip()
    env = {**os.environ, "GIT_INDEX_FILE": str(workspace / "public-index")}
    command = ("git", "-C", str(exported), f"--git-dir={gitdir}", f"--work-tree={exported}")
    run(*command, "add", "-f", "-A", "--", ".", env=env)
    return output(*command, "write-tree", env=env)


def grade_reference(private: Path, image: str) -> None:
    container = output(
        "docker",
        "create",
        "--network",
        "none",
        "--workdir",
        "/submission",
        image,
        "checker",
        "check",
        ".",
        ".",
    )
    try:
        run("docker", "cp", f"{private}/.", f"{container}:/submission")
        run("docker", "start", "-a", container)
        if output("docker", "wait", container) != "0":
            raise ValueError("The reference solution failed")
    finally:
        subprocess.run(["docker", "rm", "-f", container], stdout=subprocess.DEVNULL, check=False)
    print("Reference solution passed")


def stage_image(args: argparse.Namespace) -> None:
    private_commit = commit_at(args.private_repo, args.private_ref)
    timestamp = cutoff_at(args.task_cutoff)
    if not IMAGE.fullmatch(f"{args.image_repository}@sha256:{'0' * 64}"):
        raise ValueError("The staging image repository must exclude the tag and credentials")
    if not IMAGE.fullmatch(args.base_image):
        raise ValueError("Pin the checker and toolchain base image by its registry digest")
    build = [private_commit, timestamp, args.base_image, args.image_repository]
    build_id = sha256(json.dumps(build).encode())
    state_path = args.state_dir / f"image-{build_id}.json"
    tag = f"{args.image_repository}:release-{build_id}"
    with locked_state(state_path) as state:
        if digest := state.get("image"):
            print(f"Staged image: {digest}")
            return

        with tempfile.TemporaryDirectory() as temporary:
            private = Path(temporary) / "private"
            archive(args.private_repo, private_commit, private)
            run(
                "docker",
                "build",
                "--tag",
                tag,
                "--file",
                str(private / "testenv.docker"),
                "--label",
                f"org.opencontainers.image.revision={private_commit}",
                "--label",
                f"org.manytask.task-cutoff={timestamp}",
                "--build-arg",
                f"BASE_IMAGE={args.base_image}",
                "--build-arg",
                f"TASK_CUTOFF={timestamp}",
                str(private),
            )
            grade_reference(private, tag)
            run("docker", "push", tag)
            digests = json.loads(
                output("docker", "image", "inspect", "--format", "{{json .RepoDigests}}", tag)
            )
            digest = next(
                (
                    value
                    for value in (digests or [])
                    if value.startswith(f"{args.image_repository}@")
                ),
                "",
            )
            if not IMAGE.fullmatch(digest):
                raise ValueError("Read the staged image's registry digest before retrying")
            write_json(state_path, {"image": digest})
            print(f"Staged image: {digest}")


def stage_public(args: argparse.Namespace) -> None:
    private_commit = commit_at(args.private_repo, args.private_ref)
    timestamp = cutoff_at(args.task_cutoff)
    parent = commit_at(args.public_repo, args.public_base) if args.public_base else None
    export_id = sha256(json.dumps([private_commit, parent, args.provider, timestamp]).encode())
    ref = f"refs/manytask/releases/{export_id}"
    state_path = args.state_dir / f"export-{export_id}.json"
    with locked_state(state_path) as state:
        if existing := state.get("commit"):
            if commit_at(args.public_repo, ref) != existing:
                raise ValueError("The staged public ref no longer identifies the saved commit")
            print(f"Staged public commit: {existing}")
            return

        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            private = workspace / "private"
            archive(args.private_repo, private_commit, private)
            tree = export_tree(private, args.public_repo, timestamp, args.provider, workspace)

        parent_args = ["-p", parent] if parent else []
        commit = (
            git(
                args.public_repo,
                "commit-tree",
                tree,
                *parent_args,
                "-m",
                "chore: publish course assignments",
            )
            .decode()
            .strip()
        )
        git(args.public_repo, "update-ref", ref, commit)
        write_json(state_path, {"commit": commit})
        print(f"Staged public commit: {commit}")


def release_target(args: argparse.Namespace, manifest: ReleaseManifest) -> dict[str, str]:
    base = args.api_base.rstrip("/")
    url = urlsplit(base)
    if (
        url.scheme != "https"
        or not url.netloc
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        raise ValueError("Supply the HTTPS Manytask course API base with no credentials")
    if not url.path.endswith(f"/api/{manifest.course_name}"):
        raise ValueError("The API base must match the course in the manifest")
    branch = f"refs/heads/{args.public_branch}"
    git(args.public_repo, "check-ref-format", branch)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", args.public_remote):
        raise ValueError("Use a named public remote")
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}", args.image_tag):
        raise ValueError("Supply the grading image tag used by the course")
    remote = git(args.public_repo, "remote", "get-url", args.public_remote)
    if remote != git(args.public_repo, "remote", "get-url", "--push", args.public_remote):
        raise ValueError("Configure a remote with the same fetch and push URL")
    remote_url = urlsplit(remote.decode().strip())
    if remote_url.scheme in {"http", "https"} and (remote_url.username or remote_url.password):
        raise ValueError("Use a Git credential helper for the assignment repository")
    return {
        "api_base": base,
        "public_branch": branch,
        "public_remote": args.public_remote,
        "remote_sha256": sha256(remote),
        "image_tag": args.image_tag,
    }


def current_public(repo: Path, target: dict[str, str]) -> str | None:
    result = git(
        repo, "ls-remote", "--refs", target["public_remote"], target["public_branch"]
    ).split()
    if not result:
        return None
    commit = result[0].decode()
    git(repo, "fetch", "--no-tags", target["public_remote"], target["public_branch"])
    return commit


def check_grade_image(manifest: ReleaseManifest, private: Path) -> None:
    run("docker", "pull", manifest.grade_image)
    labels = (
        json.loads(
            output(
                "docker",
                "image",
                "inspect",
                "--format",
                "{{json .Config.Labels}}",
                manifest.grade_image,
            )
        )
        or {}
    )
    if labels.get("org.opencontainers.image.revision") != manifest.private_commit:
        raise ValueError("The grader image was built from a different private commit")
    if labels.get("org.manytask.task-cutoff") != manifest.task_cutoff:
        raise ValueError("The grader image was built with a different task selection time")
    grade_reference(private, manifest.grade_image)


def preview(
    args: argparse.Namespace, manifest: ReleaseManifest, state_path: Path, state: dict[str, Any]
) -> None:
    target = release_target(args, manifest)
    public = current_public(args.public_repo, target)
    candidate = commit_at(args.public_repo, manifest.public_commit)
    if public is not None:
        git(args.public_repo, "merge-base", "--is-ancestor", public, candidate)

    with tempfile.TemporaryDirectory() as temporary:
        workspace = Path(temporary)
        private = workspace / "private"
        archive(args.private_repo, manifest.private_commit, private)
        tree = export_tree(
            private, args.public_repo, manifest.task_cutoff, manifest.provider, workspace
        )
        if tree != git(args.public_repo, "rev-parse", f"{candidate}^{{tree}}").decode().strip():
            raise ValueError("Candidate commit does not match the reviewed public export")
        check_grade_image(manifest, private)

    base = public or output(
        "git", "-C", str(args.public_repo), "hash-object", "-t", "tree", "-w", "--stdin", input=b""
    )
    run("git", "-C", str(args.public_repo), "diff", "--no-ext-diff", base, candidate)
    print(f"Release ID: {manifest.release_id}")
    if state.get("target") != target or state.get("publication") != candidate:
        write_json(
            state_path,
            {"target": target, "previous_public": public, "publication": candidate},
            replace=True,
        )
    elif not state.get("steps"):
        state["previous_public"] = public
        write_json(state_path, state, replace=True)


def image_live(manifest: ReleaseManifest, target: dict[str, str]) -> str:
    return f"{manifest.grade_image.rsplit('@', 1)[0]}:{target['image_tag']}"


def promote_image(manifest: ReleaseManifest, target: dict[str, str]) -> None:
    image = image_live(manifest, target)
    expected = manifest.grade_image.rsplit("@", 1)[1]
    run(
        "skopeo",
        "copy",
        "--all",
        "--preserve-digests",
        f"docker://{manifest.grade_image}",
        f"docker://{image}",
    )
    metadata = json.loads(output("skopeo", "inspect", f"docker://{image}"))
    if metadata["Digest"] != expected:
        raise ValueError("The live grading tag could not be verified at the release digest")


def upload_config(config: bytes, target: dict[str, str]) -> None:
    token = os.environ.get("MANYTASK_TOKEN")
    if not token:
        raise ValueError("Set MANYTASK_TOKEN before applying the release")
    response = requests.post(
        f"{target['api_base']}/update_config",
        data=config,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/x-yaml"},
        allow_redirects=False,
        timeout=30,
    )
    if response.status_code != 200:
        raise ValueError(
            f"Manytask declined the release configuration with HTTP {response.status_code}"
        )


def apply(
    args: argparse.Namespace, manifest: ReleaseManifest, state_path: Path, state: dict[str, Any]
) -> None:
    target = release_target(args, manifest)
    if args.confirm != manifest.release_id or state.get("target") != target:
        raise ValueError("Preview the release on these targets and confirm the printed release ID")
    config = manifest.verify_config(args.private_repo)
    if not os.environ.get("MANYTASK_TOKEN"):
        raise ValueError("Set MANYTASK_TOKEN before applying the release")
    public = current_public(args.public_repo, target)
    candidate = state["publication"]
    if public not in {state["previous_public"], candidate}:
        raise ValueError("Public branch changed since preview. Prepare a new public diff.")

    steps = state.setdefault("steps", [])
    if "public" in steps and public != candidate:
        raise ValueError("The published public revision was changed outside this release")
    if "image" not in steps:
        promote_image(manifest, target)
        steps.append("image")
        write_json(state_path, state, replace=True)
    elif "config" not in steps:
        metadata = json.loads(
            output("skopeo", "inspect", f"docker://{image_live(manifest, target)}")
        )
        if metadata["Digest"] != manifest.grade_image.rsplit("@", 1)[1]:
            raise ValueError("The published grading image was changed outside this release")
    if "public" not in steps:
        if public != candidate:
            git(
                args.public_repo,
                "push",
                target["public_remote"],
                f"{candidate}:{target['public_branch']}",
            )
        if current_public(args.public_repo, target) != candidate:
            raise ValueError("Could not verify the public release commit")
        steps.append("public")
        write_json(state_path, state, replace=True)
    if "config" not in steps:
        upload_config(config, target)
        steps.append("config")
        write_json(state_path, state, replace=True)
    print(f"Applied release {manifest.release_id}")


def add_shared_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--private-repo", type=Path, default=Path("."))
    parser.add_argument("--state-dir", type=Path, default=Path(".manytask-release-state"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("stage-image")
    add_shared_options(build)
    build.add_argument("--private-ref", required=True)
    build.add_argument("--task-cutoff", required=True)
    build.add_argument("--base-image", required=True)
    build.add_argument("--image-repository", required=True)
    staging = commands.add_parser("stage-public")
    add_shared_options(staging)
    staging.add_argument("--private-ref", required=True)
    staging.add_argument("--task-cutoff", required=True)
    staging.add_argument("--provider", choices=("gitlab", "sourcecraft"), required=True)
    staging.add_argument("--public-repo", type=Path, required=True)
    staging.add_argument("--public-base")

    for name in ("preview", "apply"):
        command = commands.add_parser(name)
        add_shared_options(command)
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--public-repo", type=Path, required=True)
        command.add_argument("--public-remote", default="origin")
        command.add_argument("--public-branch", required=True)
        command.add_argument("--api-base", required=True)
        command.add_argument("--image-tag", required=True)
        if name == "apply":
            command.add_argument("--confirm", required=True)

    args = parser.parse_args()
    try:
        if args.command == "stage-image":
            stage_image(args)
        elif args.command == "stage-public":
            stage_public(args)
        else:
            manifest = ReleaseManifest.load(args.manifest)
            manifest.verify_config(args.private_repo)
            state_path = args.state_dir / f"{manifest.release_id}.json"
            with locked_state(state_path) as state:
                operation = preview if args.command == "preview" else apply
                operation(args, manifest, state_path, state)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.CalledProcessError,
        requests.RequestException,
        yaml.YAMLError,
    ) as exc:
        detail = (
            "external command failed"
            if isinstance(exc, subprocess.CalledProcessError)
            else str(exc)
        )
        parser.exit(1, f"Could not finish release operation: {detail}\n")


if __name__ == "__main__":
    main()
