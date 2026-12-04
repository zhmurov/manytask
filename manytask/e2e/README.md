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
