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
from datetime import datetime, timezone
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
    run(
        "skopeo",
        "copy",
        "--all",
        "--preserve-digests",
        f"docker://{manifest.grade_image}",
        f"docker://{image}",
    )
    verify_live_image(manifest, target)


def verify_live_image(manifest: ReleaseManifest, target: dict[str, str]) -> None:
    metadata = json.loads(output("skopeo", "inspect", f"docker://{image_live(manifest, target)}"))
    if metadata["Digest"] != manifest.grade_image.rsplit("@", 1)[1]:
        raise ValueError("The live grading tag differs from the release digest")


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
    if (
        args.confirm != state.get("operation_id", manifest.release_id)
        or state.get("target") != target
    ):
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
        verify_live_image(manifest, target)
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
    save_history(args.state_dir, manifest, state)
    print(f"Applied release {manifest.release_id}")


def save_history(directory: Path, manifest: ReleaseManifest, state: dict[str, Any]) -> None:
    operation_id = state.get("operation_id", manifest.release_id)
    path = directory / "history" / f"{operation_id}.json"
    try:
        write_json(
            path,
            {
                "operation": "rollback" if "rolled_back_from" in state else "apply",
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "course_name": manifest.course_name,
                "release_id": manifest.release_id,
                "config_sha256": manifest.config_sha256,
                "grade_image": manifest.grade_image,
                "previous_public": state["previous_public"],
                "published_commit": state["publication"],
                "rolled_back_from": state.get("rolled_back_from"),
            },
        )
    except FileExistsError:
        pass


def task_definitions(config: bytes) -> dict[str, tuple[dict, dict, bool]]:
    document = yaml.safe_load(config)
    result = {}
    deadline_settings = {
        key: value for key, value in document["deadlines"].items() if key != "schedule"
    }
    for group in document["deadlines"].get("schedule", []):
        settings = {key: value for key, value in group.items() if key != "tasks"}
        for task in group.get("tasks", []):
            enabled = bool(group.get("enabled", True) and task.get("enabled", True))
            result[task["task"]] = ({**deadline_settings, **settings}, task, enabled)
    return result


def changed_tasks(current: bytes, previous: bytes) -> list[str]:
    before, after = task_definitions(current), task_definitions(previous)
    messages = []
    for task in sorted(before.keys() | after.keys()):
        old, selected = before.get(task), after.get(task)
        if old is None:
            messages.append(f"{task}: restore task")
        elif selected is None or old[2] and not selected[2]:
            messages.append(f"{task}: remove from the active course")
        elif not old[2] and selected[2]:
            messages.append(f"{task}: enable task")
        elif old != selected:
            messages.append(f"{task}: restore score, deadline or task settings")
    return messages


def preview_rollback(
    args: argparse.Namespace, selected: ReleaseManifest, current: ReleaseManifest
) -> str:
    if (selected.course_name, selected.provider) != (current.course_name, current.provider):
        raise ValueError("Both manifests must refer to the same course and provider")
    previous_config = selected.verify_config(args.private_repo)
    current_config = current.verify_config(args.private_repo)
    target = release_target(args, selected)
    public = current_public(args.public_repo, target)
    if public is None:
        raise ValueError("The course does not have a published public branch")
    public_tree = git(args.public_repo, "rev-parse", f"{public}^{{tree}}")
    expected = git(args.public_repo, "rev-parse", f"{current.public_commit}^{{tree}}")
    if public_tree != expected:
        raise ValueError("The current public tree differs from the active release manifest")
    verify_live_image(current, target)
    selected_tree = (
        git(args.public_repo, "rev-parse", f"{selected.public_commit}^{{tree}}").decode().strip()
    )

    with tempfile.TemporaryDirectory() as temporary:
        private = Path(temporary) / "private"
        archive(args.private_repo, selected.private_commit, private)
        check_grade_image(selected, private)

    operation_id = sha256(
        json.dumps(
            [selected.release_id, current.release_id, public, target], sort_keys=True
        ).encode()
    )
    state_path = args.state_dir / f"{operation_id}.json"
    with locked_state(state_path) as state:
        if not state:
            commit = public
            if public_tree.decode().strip() != selected_tree:
                commit = (
                    git(
                        args.public_repo,
                        "commit-tree",
                        selected_tree,
                        "-p",
                        public,
                        "-m",
                        "chore: restore an earlier course release",
                    )
                    .decode()
                    .strip()
                )
                git(
                    args.public_repo,
                    "update-ref",
                    f"refs/manytask/rollbacks/{operation_id}",
                    commit,
                )
            write_json(
                state_path,
                {
                    "operation_id": operation_id,
                    "release_id": selected.release_id,
                    "rolled_back_from": current.release_id,
                    "target": target,
                    "previous_public": public,
                    "publication": commit,
                },
            )
    run("git", "-C", str(args.public_repo), "diff", "--no-ext-diff", public, selected.public_commit)
    print("Affected tasks:")
    for message in changed_tasks(current_config, previous_config) or [
        "Course task settings match."
    ]:
        print(f"  {message}")
    print(f"Rollback confirmation: {operation_id}")
    return operation_id


def print_history(directory: Path, course: str | None) -> None:
    entries = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in (directory / "history").glob("*.json")
    ]
    for entry in sorted(entries, key=lambda event: event["completed_at"]):
        if course is None or entry["course_name"] == course:
            print(json.dumps(entry, ensure_ascii=False))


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

    for name in ("preview", "apply", "preview-rollback", "rollback"):
        command = commands.add_parser(name)
        add_shared_options(command)
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--public-repo", type=Path, required=True)
        command.add_argument("--public-remote", default="origin")
        command.add_argument("--public-branch", required=True)
        command.add_argument("--api-base", required=True)
        command.add_argument("--image-tag", required=True)
        if name in {"apply", "rollback"}:
            command.add_argument("--confirm", required=True)
        if name == "preview-rollback":
            command.add_argument("--current-manifest", type=Path, required=True)

    history = commands.add_parser("history")
    history.add_argument("--state-dir", type=Path, default=Path(".manytask-release-state"))
    history.add_argument("--course")

    args = parser.parse_args()
    try:
        if args.command == "stage-image":
            stage_image(args)
        elif args.command == "stage-public":
            stage_public(args)
        elif args.command == "history":
            print_history(args.state_dir, args.course)
        else:
            manifest = ReleaseManifest.load(args.manifest)
            manifest.verify_config(args.private_repo)
            if args.command == "preview-rollback":
                preview_rollback(args, manifest, ReleaseManifest.load(args.current_manifest))
                return
            operation_id = manifest.release_id
            if args.command == "rollback":
                if not re.fullmatch(r"[0-9a-f]{64}", args.confirm):
                    raise ValueError("Use the confirmation from preview-rollback")
                operation_id = args.confirm
            state_path = args.state_dir / f"{operation_id}.json"
            with locked_state(state_path) as state:
                if args.command == "rollback" and (
                    "rolled_back_from" not in state
                    or state.get("release_id") != manifest.release_id
                ):
                    raise ValueError("Preview the rollback with this release manifest")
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
