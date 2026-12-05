# Isolated GitLab test stack

From `manytask/`, run the stack smoke test with the component's development
environment and Docker Compose v2:

```sh
make test-e2e-stack E2E_DOCKER_HOST=unix:///path/to/dedicated/docker.sock
```

Use a dedicated, empty Docker daemon with at least 8 GB RAM. On macOS, a separate
Colima profile with `--activate=false` keeps the active development context
unchanged. No host ports are published. The script refuses daemons containing
any containers, including stopped containers.

The stack builds the checked-out Manytask image, starts GitLab, its registry,
a runner service and PostgreSQL, and creates a test-only GitLab OAuth client.
The smoke test checks GitLab readiness, the Manytask health endpoint, the runner
binary and the registry endpoint.

Docker Compose receives generated credentials through its subprocess environment.
The saved Compose specification references variables. Artifacts under `.tmp/e2e/`
include a result manifest, redacted logs on failure and a cleanup summary. The
Compose project, volumes and private network are removed by default, including
on errors or interruption. Use `--keep-on-failure` for explicitly retained
debugging on the dedicated daemon.

## Course lifecycle

Run `make test-e2e E2E_DOCKER_HOST=unix:///path/to/dedicated/docker.sock`
on the same dedicated daemon. Configure its insecure registry subnet
`172.28.0.0/16` only for this environment. On a dedicated Colima profile this
is the `docker.insecure-registries` setting.

The driver authenticates the teacher and student through GitLab OAuth using
Manytask's real forms. It configures the isolated course release to use the
checked-out checker wheel, runs GitLab's release jobs, verifies the public export
and enrolls a student. Two real student pushes must yield 67/100 and 100/100 in
Manytask. The GitLab registry and runner execute the same template jobs used
by the course. The driver receives fresh credentials through stdin and relays
the disposable runner authentication token through container-private tmpfs.

The separate **GitLab course lifecycle** workflow runs for pull requests that
change the suite and can also be started manually for a release candidate.
It uploads the redacted job traces, service logs and result manifests.
