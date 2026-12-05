"""Relay checker results to the course from the private workflow process."""

import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def post(path: str, values: dict[str, Any], token: str, *, form: bool = False) -> dict[str, Any]:
    payload = urlencode(values).encode() if form else json.dumps(values).encode()
    request = Request(
        f"{os.environ['MANYTASK_API_URL'].rstrip('/')}/{path}",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/x-www-form-urlencoded" if form else "application/json",
        },
    )
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        result: dict[str, Any] = json.load(response)
    return result


def start(receipt_path: Path, token: str) -> None:
    env = os.environ
    metadata = {
        "event_id": env["EVENT_ID"],
        "student_repository_id": env["STUDENT_REPO_ID"],
        "caller_id": env["SOURCECRAFT_CALLER_ID"],
        "sha": env["COMMIT_SHA"],
        "before_sha": env["BASE_SHA"],
        "grading_repository_id": env["SOURCECRAFT_REPO_ID"],
        "grading_run_slug": env["SOURCECRAFT_RUN_ID"],
        "dispatcher_run_slug": env["DISPATCHER_RUN_SLUG"],
        "config_version": env["SOURCECRAFT_COMMIT_SHA"],
        "checker_version": env["COURSE_GRADE_IMAGE"],
    }
    for attempt in range(10):
        try:
            receipt = post("submissions/sourcecraft/runs", metadata, token)
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            return
        except HTTPError as error:
            if error.code not in {404, 409} or attempt == 9:
                raise
            time.sleep(2)


def transmit_scores(receipt: dict[str, Any], results_path: Path) -> None:
    if results_path.is_symlink() or not results_path.is_file() or results_path.stat().st_size > 1024 * 1024:
        raise ValueError("Invalid checker result artifact")
    with results_path.open(encoding="utf-8") as results:
        for record in results:
            result = json.loads(record)
            task = result["task"]
            values = {
                "task": task, "run_id": receipt["run_id"], "contract_version": "1", "verdict": result["verdict"]
            }
            if result["score"] is not None:
                values["score"] = result["score"]
            post("report", values, receipt["task_credentials"][task], form=True)


def main() -> None:
    operation, receipt_file, *args = sys.argv[1:]
    receipt_path = Path(receipt_file)
    token = os.environ["MANYTASK_TOKEN"]
    if operation == "start":
        start(receipt_path, token)
        return
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if operation == "scores":
        transmit_scores(receipt, Path(args[0]))
    elif operation == "finish":
        outcome, phase = args
        post(
            f"submissions/sourcecraft/runs/{receipt['run_id']}/finish",
            {"outcome": outcome, "failure_stage": None if outcome == "success" else phase},
            token,
        )
    else:
        raise ValueError("Invalid reporting operation")


if __name__ == "__main__":
    try:
        main()
    except HTTPError as error:
        raise SystemExit(f"Manytask reporting failed (HTTP {error.code})") from None
