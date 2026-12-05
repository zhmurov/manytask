# Verification scenarios

Run these control requests in an isolated Manytask checkout. The baseline
commands exercise existing behavior and give you a starting point for the
requested change. Add or adapt assertions for the outcome of that change. Use
the [development setup](development.md#set-up-the-environment) for dependencies
and [test instructions](development.md#run-the-checks) for Docker, local config,
and full component checks. Paths in the scenario text start at the checkout root.

## Send an optional report field from checker to web

> Use $manytask-dev to send an optional `submission_ref` in the checker report
> and echo it in the web response when supplied. Existing config and older
> reports should keep working. Verify the resulting score in PostgreSQL.

Trace `checker/checker/plugins/manytask.py` from its Args model through the
form or multipart POST and follow `manytask/manytask/api.py` from `/report`
through score storage. Review other endpoint clients, including
`mr-reviewer/app/manytask/client.py`, for compatibility with the response.

Extend `manytask/tests/test_checker_report_integration.py` and its minimal
course in `manytask/tests/fixtures/reporting_course/`. Keep the installed
checker subprocess, loopback HTTP server, and separate database read. Exercise
the wire value in the HTTP response and the variant without the field, and
confirm both variants persist the expected score. A passing baseline verifies
the existing score of 100. Add an assertion for the new field alongside it.

Run from `manytask/` after installing the editable checker there and making
Docker reachable:

```bash
make copy-common-config
.venv/bin/python -m pytest -o addopts= --cov-report term-missing \
  --cov=manytask tests/test_checker_report_integration.py
```

## Change an RMS method

> Use $manytask-dev to add an optional repository setting to
> `RmsApi.create_project`. Preserve existing enrollment and access recovery
> for courses that omit it.

Follow the `create_project` route in `manytask/manytask/web.py` to
`manytask/manytask/abstract.py`. Check the GitLab, SourceCraft, and mock adapters.
Use provider-specific expectations for unsupported settings. Check the course
route with the mock and provider behavior in the adapter suites. Verify that
the new setting reaches the provider where supported and that the default,
existing repositories, and retries preserve their previous behavior.

Run from `manytask/` with the same setup:

```bash
.venv/bin/python -m pytest -o addopts= --cov-report term-missing --cov=manytask \
  tests/test_abstract.py tests/test_glab.py tests/test_sourcecraft.py \
  tests/test_mock_rms.py tests/test_web.py
```

## Change which course files are published

> Use $manytask-dev to publish a new student fixture under the Python example
> task in `course-template/` while retaining the teacher-only fixture, hidden
> tests, and reference solution in the private source.

Trace `course-template/.checker.yml` through the checker CLI and exporter.
Check the rule precedence, including why a broad public pattern overrides
private patterns. Use existing exporter fixtures for automated assertions.
Verify that dry-run leaves the destination empty, that a local export contains
the student fixture, public test, and stub, and that it excludes the teacher
fixture, private test, and release-only config. Check the contents of the
exported solution path against the stub.

Run from `checker/` and follow the [disposable export instructions](development.md#check-a-public-course-export):

```bash
make copy-common-config
.venv/bin/python -m pytest --cov-report term-missing --cov=checker \
  --skip-firejail tests/test_exporter.py tests/test_export_destination.py
```

## Retry score reports in the reviewer

> Use $manytask-dev to review whether a failed score report can be retried
> after a newer score comment has already been applied and replace that score.

Follow `mr-reviewer/app/worker/score.py` into the Manytask client and processed
comment store. Check the existing success, terminal, and transient tests with
fake hosting and Redis. To test ordering, use two admin comments on one MR with
different scores. Fail only the older report during the first poll, accept the
newer report, and acknowledge all requests in the second poll. Inspect outbound
calls and processed state. A safe implementation keeps the newer score and
skips the acknowledged comment. A second outbound report for the older score
exposes an ordering gap because the worker sends `allow_reduction=True`.
The existing baseline tests alone only verify the individual outcomes.

Run from `mr-reviewer/`:

```bash
.venv/bin/python -m pytest --no-cov \
  tests/test_worker_score.py tests/test_worker_e2e.py tests/test_storage_processed_store.py
```
