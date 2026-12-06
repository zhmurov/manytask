# API and Testing Script Interface 

## Checker script 

Please refer to Manytask plugin if you are using Checker (look for `plugins/manytask.py` in Checker folder).

## Custom script 

However, you can implement your own checker just use the Manytask api. Note that all the endpoints require `Authorization: Bearer <token>` or `Authorization: <token>` (deprecated) header contain `MANYTASK_COURSE_TOKEN`, to validate it's authorized checker. The `<course_name>` is the unique name of the course.
  
| method | api endpoint                | description                                       | required in body                                                          | optional in body                                                                                                      | return                                                               |
|--------|-----------------------------|---------------------------------------------------|---------------------------------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------|----------------------------------------------------------------------|
| POST   | `/api/<course_name>/report`               | report a check result and update the student's score on success | `task`, either `username` or `user_id` | `verdict`, `score`, `check_deadline`, `allow_reduction` (required to persist a negative score), `submit_time` (`%Y-%m-%d %H:%M:%S%z`), `commit_time` (deprecated), multipart/form-data source files | `user_id`, `username`, `task`, `verdict`, `score`, `commit_time`, `submit_time` |
| GET    | `/api/<course_name>/score`                | get student's score                               | `task`, `username`, `user_id` (deprecated)                                | -                                                                                                                     | `user_id`, `username`, `task`, `score`                               |
| POST   | `/api/<course_name>/update_config`        | update course to sent `config`                    | \*config yaml file\* (see examples)                                       | -                                                                                                                     | -                                                                    |
| GET    | `/api/<course_name>/ping`                 | validate course-token without side effects        | -                                                                         | -                                                                                                                     | `course`, `ok`                                                       |
| GET    | `/api/<course_name>/is_admin`             | check whether RMS user is a course admin          | exactly one nonblank `rms_username` or `rms_id` (query string)           | -                                                                                                                     | `rms_username`, `is_admin`                                           |
| GET    | `/api/<course_name>/deadlines`            | machine-readable list of tasks with deadlines     | -                                                                         | -                                                                                                                     | `course`, `tasks` (list of `{task_name, group, deadline, score, is_bonus, is_large}`) |

The `/report` form accepts `OK` and `FAIL` verdicts. An omitted verdict defaults to `OK`.
An `OK` report without a score uses the task maximum. A `FAIL` report keeps the existing
score and grade and returns the existing task score, or zero when no score exists.

Accepted reports are stored with their verdict and submission and receipt times.
Successful reports save the task score together with the history row. Reports require an existing enrollment.

Version 1 reports add the form fields `contract_version=1` and `run_id`. The ID refers to a run
registered by the trusted provider adapter. Each push and rerun has its own identity.
A repeat of the same result for a run and task returns the original score and submission time.
Conflicting results return HTTP 409. Legacy forms omit both fields and create a row for each accepted report.

An optional private S3-compatible snapshot archive uses `MANYTASK_SUBMISSION_ARCHIVE_BUCKET` and an
optional HTTPS `MANYTASK_SUBMISSION_ARCHIVE_ENDPOINT`. Use a private bucket with public access blocked
and use the AWS SDK credential chain for the app's restricted read/write identity.
Each push has its own archive state. The app verifies stored bytes against the SHA-256 digest
before marking a snapshot ready. Missing revisions, oversized snapshots and unverified uploads
remain visible to operators for retry.

For GitLab push ingestion, register a Push Hook for the pilot course at
`POST /api/<course_name>/submissions/gitlab/push`. Configure its secret as
`MANYTASK_GITLAB_SUBMISSION_WEBHOOK_TOKEN` and provide a read-only repository credential through
`MANYTASK_GITLAB_SUBMISSION_READ_TOKEN` on the Manytask server.
The server resolves the project and enrollment, saves the GitLab event ID and push range,
and fetches the exact commit into a temporary bare repository for archiving.
Replaying the GitLab event retries an incomplete archive.

Version 1 uses a short-lived bearer credential for one course, run and task.
The server uses the enrolled student and receipt time of the trusted push to apply deadline
and score rules. A version 1 request may omit the student identity. If it sends `user_id`,
the value must match the registered run. Set `MANYTASK_SCOPED_REPORT_COURSES` to a
comma-separated list of pilot courses to require scoped reports there. Older courses continue
to accept the course token.

A trusted GitLab coordinator posts to `/api/<course_name>/submissions/gitlab/runs`
before scheduling checks. It submits `push_id`, `pipeline_id`, a unique `run_id` for the
pipeline attempt, the selected `tasks`, `config_version`, and `checker_version`. The app
verifies the GitLab pipeline SHA and waits for a verified archive before returning the
Manytask run ID and its scoped task credentials.

The coordinator authenticates with `MANYTASK_GITLAB_SUBMISSION_REPORTER_TOKEN` and keeps it
and the returned credentials in its trusted execution context. Student code runs in a separate
job or sandbox with none of those credentials. The coordinator submits task results using
the scoped credentials and records the terminal run at
`POST /api/<course_name>/submissions/gitlab/runs/<run_id>/finish`.
`outcome` accepts `success`, `build_error`, `incorrect`, `timeout`, `canceled` or
`infrastructure_error`; include `failure_stage` when known. A coordinator can finish
after a failed or canceled job even when it receives no task result.

Launch the protected coordinator with
`python -m manytask.gitlab_coordinator COURSE RUN_REQUEST.json`.
Set `MANYTASK_COORDINATOR_URL` to the Manytask HTTPS origin, and set
`MANYTASK_GRADING_SCHEDULER_URL` and `MANYTASK_GRADING_SCHEDULER_TOKEN` to a
separate trusted scheduler. The coordinator uses the existing reporter token only
with Manytask. It polls the archive before scheduling, refreshes the scoped
credentials after grading, and sends the terminal outcome even when grading
fails or the coordinator receives a cancellation signal.

The scheduler receives `POST /runs` with the checked repository ID, full revision,
selected tasks and version metadata. It returns a job `id` and must honor the
`Idempotency-Key`. Its `GET /runs/<id>` reports `queued`, `running` or `finished`.
A finished response includes the same revision, a terminal outcome, an optional
failed stage and task results with `task`, `verdict` and numeric `score` for OK.
Its `POST /runs/<id>/cancel` cancels a running job. Only the trusted scheduler
assembles this response after isolated execution. Provision its checkout and
artifact validation separately and keep the coordinator credentials outside the
grading environment.

Use `flask api reconcile-gitlab-submissions COURSE PROJECT_ID HOOK_ID` to compare confirmed
GitLab deliveries with the submission journal and archive checksum. It prints one JSON record
per event. Add `--apply` to register missing pushes and recover missing or corrupted snapshots
with their original event IDs. GitLab's recent webhook history limits the events available
to this command. A historical CI import covers older records where provenance is available.

### SourceCraft push notifications

Point a SourceCraft `repository.push` webhook at `POST /api/<course_name>/submissions/sourcecraft/push`. Use a signing key configured in `MANYTASK_SOURCECRAFT_SUBMISSION_WEBHOOK_SECRET` and a separate read credential in `MANYTASK_SOURCECRAFT_SUBMISSION_READ_TOKEN`. Manytask verifies the signed request, repository ID, and enrolled pusher before capturing the exact SHA. The response includes `push_id` and `archive_state`. Tag updates and branch deletions return 204.


### SourceCraft private grading

The dispatcher subscribes to `repository.push` and forwards the event ID, revision range, student repository ID and its run number. The shared private workflow supplies its own caller, repository and run IDs. It uses the course credential to register through `POST /api/<course_name>/submissions/sourcecraft/runs`. Registration requires the same pusher, revision and repository as the signed delivery, a ready archive, and a live record of the private grading run. It records both run numbers and returns scoped task credentials.

The course template keeps both the course credential and scoped credentials out of the student container. Its private relay posts checker results and the terminal outcome with the failure stage. The run URL refers to the verified private run. Configure the course credential in the private repository only. Exercise the live event ID, caller ID and artifact isolation on a disposable SourceCraft course before enabling scoring.

Use `flask api reconcile-sourcecraft-submissions COURSE DELIVERIES.jsonl` to compare retained SourceCraft pushes to the journal. Each line contains `event`, `event_id`, `signature`, and `body_base64` holding the original signed request bytes. A trusted receiver may retain those bytes for replay. Add `--apply` to repair verified gaps if the revision is still available. The output lists any associated dispatcher and grader runs. The public SourceCraft REST schema exposes CI runs but no history of push webhook deliveries, so the input must come from actual retained deliveries and only covers events that were retained.

### SourceCraft student repository access

A course administrator can send `PATCH /api/<course_name>/student-repository/<user_id>/access` with `{"revoked": true}` to remove the Manytask developer role from a student's verified repository, including from a pending invitation. `user_id` is the Manytask database ID. Use `{"revoked": false}` to restore access. A revoked student cannot restore access through enrollment recovery. The same request can be retried after a provider failure. Course and namespace roles in Manytask do not grant organization-wide SourceCraft administrator privileges.

Use a browser session to read `GET /api/<course_name>/submissions/<task_name>`.
It returns the latest attempts and a `next_before_id` cursor for earlier ones. Pass
`?before_id=<cursor>` for another page. Students see their own history. Course
administrators can pass `?username=<student>` to open an enrolled student's history.
The per-attempt `download_url` rechecks access and verifies the archived bytes before
returning a private ZIP attachment.
