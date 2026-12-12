# manytask sandbox — course template

This repository is the **reference course template** for [Manytask](https://manytask.org).
Fork or copy it to bootstrap a new course in minutes.

The template demonstrates the standard *Course as Code* layout:

- One **private** repository (this one) containing reference solutions, hidden tests, configs.
- One **public** repository that is auto-generated from the private one by `checker export`.
- One **student repository** per participant. GitLab uses a students group;
  SourceCraft uses a repository prefix within the organization.

See the upstream docs:

- Concept: [Course as Code](https://manytask.org/03_teachers/01_course_as_code.html)
- Checker configuration: <https://manytask.org/03_teachers/05_checker_configuration.html>
- `.checker.yml` reference: <https://manytask.org/06_reference/02_checker_yml.html>
- Checker pipelines and plugins: <https://manytask.org/03_teachers/08_checker_pipelines_and_plugins.html>

---

## What is in here

```
.
├── .checker.yml          # checker structure, export rules, testing pipeline
├── .manytask.yml         # course settings + deadlines schedule
├── .gitlab-ci.yml        # CI for grading student submissions (lives in public)
├── .releaser-ci.yml      # GitLab CI for releasing the course
├── .sourcecraft/ci.yaml  # SourceCraft private release and shared grader
├── .sourcecraft.public/ci.yaml  # SourceCraft dispatcher to install on export
├── .dockerignore         # excludes Git metadata and local secrets from builds
├── base.docker           # checker + language toolchains, built before checks
├── testenv.docker        # exports private reference in a two-stage Docker build
├── pyproject.toml        # python toolchain dependencies
└── python/
    └── add/              # example task: sum of two integers
        ├── .task.yml
        ├── README.md
        ├── add.py            # reference solution (NOT exported)
        ├── add.py.template   # becomes add.py in the public repo
        ├── test_public.py    # visible to students
        ├── test_private.py   # hidden, used for grading
        └── conftest.py       # makes `from add import add` work in pytest
```

The template includes one sample task for each of Python, C++, Bash, Go, and
Rust. Keep the corresponding groups in `.manytask.yml` for the languages you use.

---

## Set up a GitLab course

### 1. Create two empty GitLab projects

| Project | Visibility | Purpose |
|---|---|---|
| `<your-course>/private` | private | This template. Holds solutions and hidden tests. |
| `<your-course>/public`  | internal | Auto-generated. Students fork from here. |

Also create an empty group `<your-course>/students` — Manytask will create
per-student forks of `public` inside it.

### 2. Copy this template into your private project

The template lives in the `course-template/` folder of the Manytask repo, so
clone that repo and copy the template into the existing private clone.

```bash
git clone https://github.com/manytask/manytask.git
git clone '<private-repository-clone-url>' private
rsync -a --exclude deploy.sh manytask/course-template/ private/
cd private
```

Replace `<private-repository-clone-url>` with your GitLab clone URL. Configure
CI before the first push.

### 3. Edit the configs

Change at least these fields:

- `.checker.yml` -> `export.destination` -> URL of your `public` repo
- `.checker.yml` -> `testing.report_pipeline` -> `report_url` for your course
- `.manytask.yml` -> `settings`, `ui.task_url_template`, `ui.links`, and `deadlines.schedule`
- `.releaser-ci.yml` -> `REGISTRY`, `MANYTASK_URL`, `COURSE_NAME`, and `PUBLIC_REPO_URL`

### 4. Set required GitLab CI/CD variables

In the private project, set **Settings → CI/CD → General pipelines → CI/CD
configuration file** to `.releaser-ci.yml`. Use **Settings → CI/CD → Variables**
for the private release credentials. Manytask adds `MANYTASK_TOKEN` as a hidden, masked variable to the public repository,
students group, and any private repository it creates with the course. For a
repository created separately, add the course token as `MANYTASK_TOKEN` there.

| Variable | Where to get it | Used for |
|---|---|---|
| `GITLAB_API_TOKEN` | Assignment project access token with `write_repository` and permission to push the export branch | `checker export --commit` push to the assignment repository |
| `DOCKER_AUTH_CONFIG` | Docker auth JSON for a token with `read_registry` + `write_registry` | pull and publish release images when job credentials lack access |
| `MANYTASK_TOKEN` | course token from your Manytask admin panel | deploy `.manytask.yml` and report scores |

The grading job reads `report_pipeline` from the testenv image. Set
`report_url` to `https://<manytask-host>/api/<course-name>/report` in the
private `.checker.yml` before building the image. When GitLab provides the
student login and `MANYTASK_TOKEN`, a checker that supports `report_after_failure`
reports both verdicts to Manytask. The older checker pinned in `base.docker`
reports successful tasks. Manytask applies points and deadline rules to successful reports.
A job that exposes this token to student-controlled code also gives that code access to
course-level API operations.

The private pipeline builds images with **rootless BuildKit**. Registry authentication
uses `DOCKER_AUTH_CONFIG` first, then `REGISTRY_USERNAME` / `REGISTRY_PASSWORD`, then
GitLab's built-in job credentials when `REGISTRY` uses the current instance's
`CI_REGISTRY` host. If you override `REGISTRY`, the base, testenv, and cache images
all use that path. Verify image pull with a student job. If it needs credentials,
use a separate pull-only `DOCKER_AUTH_CONFIG` in the students group.

No host Docker socket, Docker-in-Docker service, or privileged runner is needed.
The runner must allow user namespaces inside the job container. On Docker executors,
an `operation not permitted` or `newuidmap` error can require the following settings
in the runner's `config.toml`:

```toml
[runners.docker]
  security_opt = ["seccomp:unconfined", "apparmor:unconfined"]
```

BuildKit imports and exports the reusable base-image cache at
`$REGISTRY/buildkit-cache:base`. The testenv build publishes only its final stage;
it does not export intermediate stages containing the raw teacher checkout to a
registry cache. The manual image deployment promotes the built testenv to `latest`.

### 5. Register the course on manytask.org

Ask a Manytask admin to register your course, providing:
- course slug (e.g. `your-course`)
- public repo URL
- students group URL

### 6. Push to `main` and watch the pipeline

`.releaser-ci.yml` will:
1. Verify configuration with `checker validate`.
2. Build a checker/toolchain base image, then run `checker check . .`.
3. Build and publish a testenv whose final image contains only the
   `checker export-private` result.
4. On `main`, manually deploy the image, `.manytask.yml`, and public repo.

---

## Set up a SourceCraft course

1. Register the course on your SourceCraft-backed Manytask instance. Use a
   private teacher repo and an assignment repo in the SourceCraft organization
   that owns the student repositories. Copy the full template into the teacher
   clone, including its dotfiles.
2. In `.manytask.yml`, set the registered `settings.course_name`, use
   `https://sourcecraft.dev` as `settings.gitlab_base_url`, set `settings.public_repo`
   to the assignment repo slug and `settings.students_group` to the student repo
   prefix. For this template, a student task URL is
   `https://sourcecraft.dev/<org>/<prefix>-$USER_NAME/browse/$GROUP_NAME/$TASK_NAME/README.md?rev=main`.
   Set the real schedule and link the appropriate course repository. In `.checker.yml`,
   set `export.destination` to the assignment HTTPS clone URL and `export.default_branch`
   to the branch used for release.
3. In `.sourcecraft/ci.yaml`, set the organization Git URL, public repo slug,
   student repo prefix, branch, full Manytask API base URL, and both registry
   image paths. Set the same tooling image path in the literal `image.name` of
   `deploy-public`. In `.sourcecraft.public/ci.yaml`, set `ORG_SLUG` and
   `REPO_SLUG` to the organization and **private** repo.
4. Under **Repository settings → Service connections**, copy the service
   connection name and scope from its generated CI configuration. Verify that
   the service account has access in the SourceCraft organization's Identity Hub
   and can read student repositories and push to the assignment branch. Connect
   the Docker registry to the private repo and give it a Docker-capable cloud
   worker. Save the existing Manytask course token in **Repository settings →
   Secrets** as `MANYTASK_TOKEN`. The release uses it for `/update_config`.
5. In **Automations → CI/CD**, run `diagnose-auth` to verify the service account
   can read the assignment repo. Run `release` from the default branch. It
   checks all teacher solutions, builds and publishes the tooling and grade
   images, installs the dispatcher over the public export, and uploads course
   configuration to Manytask. Run another release when a new group opens so the
   assignment export and the grade image include it.
6. Push a known solution from a test student's personal repo. Check the grade
   status and `output.txt` from the student CI. The private grader checks the
   caller and commit, then runs the checker in a network-disabled container with
   the submission and private reference. The sample reports results in CI. To
   post scores, configure `report_score_manytask` in a grader that isolates
   student execution from the reporting process. Pass the verified user, task,
   score, submission time, and the course's `/report` URL to that process and
   keep the token there.

[Service connections](https://sourcecraft.dev/portal/docs/en/sourcecraft/operations/service-connections) ·
[Registry connection](https://sourcecraft.dev/portal/docs/ru/sourcecraft/operations/connect-registry) ·
[Shared workflows](https://sourcecraft.dev/portal/docs/ru/sourcecraft/concepts/public-workflows)

---

## Local development

You don't need GitLab to iterate on tasks. Install deps and run pytest directly:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e .

# run all tests
pytest

# run a single task's public tests
pytest python/add/test_public.py
```

To verify that the public export would generate a valid student repo:

```bash
python -m pip install 'manytask-checker @ git+https://github.com/manytask/manytask.git@26.2.2#subdirectory=checker'
checker validate
preview=$(mktemp -d)
checker export . "$preview"
```

For the full list of commands and config options, see the
[checker configuration docs](https://manytask.org/03_teachers/05_checker_configuration.html) and the
[`.checker.yml` reference](https://manytask.org/06_reference/02_checker_yml.html).

---

## Adding a new task

1. Create a folder: `python/<task_name>/`
2. Add files:
   - `.task.yml` with `version: 1` and `parameters.allow_change` listing the student-editable files
   - `<task_name>.py` — reference solution
   - `<task_name>.py.template` — what students will see (use `raise NotImplementedError` or stubs)
   - `test_public.py` — visible tests
   - `test_private.py` — hidden grading tests
   - `README.md` — task description
   - `conftest.py` — copy from `python/add/` if you use top-level imports
3. Register the task in `.manytask.yml` under `deadlines.schedule[python].tasks`.
4. Verify the reference solution with `checker check . .`. Publish the task
   through the course provider's release workflow when it opens.

For several tasks sharing one folder, use `.tasks.yml` with a nonempty `tasks` mapping instead of
`.task.yml`, and register each logical task name in `.manytask.yml`. See the
[shared-folder example](https://manytask.org/03_teachers/05_checker_configuration.html#several-tasks-in-one-folder).

---

## Record a release

Use the same JSON manifest for GitLab and SourceCraft. Record the private
checkout used for the build, the task selection time, the exact grading image
digest returned by the registry and the commit published to the assignment
repository. Run the recorder with the Python environment that has the checker
installed.

```bash
python .manytask-release/manifest.py \
  --provider gitlab \
  --private-ref "$PRIVATE_SHA" \
  --public-repo ./assignment-clone --public-ref "$PUBLIC_SHA" \
  --task-cutoff "$TASK_CUTOFF" --grade-image "$IMAGE_AT_DIGEST" \
  --output .manytask-release-state/my-release.json
```

Set `--provider sourcecraft` for SourceCraft. Use the UTC timestamp used at
export, even if the image is pushed later, and a registry reference of the
form `registry.example.org/course/grader@sha256:…`. The recorder reads the
configuration version and checksum directly from the private commit and prints
an ID derived from the manifest contents. Retain the manifest in teacher-only
release storage along with access to those Git objects and that image digest.

## Preview and resume an existing release

Use `release.py` from the private repository with a checker version that
supports `checker export --timestamp`. The digest-pinned base image used by
`stage-image` needs the same checker support and the course toolchains.
Authenticate Docker for the registry and configure Git credentials for the
assignment clone through its credential helper.

1. Choose one `TASK_CUTOFF` and an exact private commit for both preparation
   steps. Run `release.py stage-image --private-ref "$PRIVATE_SHA"
   --task-cutoff "$TASK_CUTOFF" --base-image "$BASE_IMAGE_AT_DIGEST"
   --image-repository "$GRADE_IMAGE_REPOSITORY"`. This builds and tests the
   reference image and pushes a staging tag. It does not change the live tag.
2. Run `release.py stage-public --private-ref "$PRIVATE_SHA"
   --task-cutoff "$TASK_CUTOFF" --provider gitlab --public-repo ./assignment-clone
   --public-base origin/main`. Use `--provider sourcecraft` for SourceCraft.
   Omit `--public-base` for the first publication to an empty branch. This
   prepares a public commit in the assignment clone. It does not publish it.
3. Record the two outputs in a manifest as described above, then preview.

```bash
python .manytask-release/release.py preview --manifest "$MANIFEST" \
  --public-repo ./assignment-clone --public-branch main \
  --api-base "https://manytask.example.org/api/your-course" --image-tag "$LIVE_TAG"
```

The preview reconstructs the assignments at the saved selection time, verifies
the grading image labels, runs the reference tests without networking, and prints
the public diff and release ID. Review both before publication. Use the live
tag configured by the student workflows, such as `latest` or `grade`.

For publication, run the same command with `apply` instead of `preview` and
`--confirm "$RELEASE_ID"`. Export `MANYTASK_TOKEN` from the course's secret
storage first. Skopeo promotes the exact image digest to the live tag using its
registry credentials. Non-force Git pushes protect the public branch, and
Manytask receives the byte-for-byte course config at the saved private commit.
The steps are checkpointed in `.manytask-release-state/`. If interrupted, use
the same manifest, target options, and directory to retry. Keep that directory
in teacher-only storage. Complete a pending release before applying another
release to the same targets.

## Roll back to a recorded release

Keep the manifests, private and public Git commits, image digests, and release
state for each course. List completed operations with
`python .manytask-release/release.py history --course your-course`.

Run the preview command with `preview-rollback`, pass the selected earlier
release as `--manifest` and the active release as `--current-manifest`.
Use the course's usual branch, API base and live image tag. The preview
verifies the live image and public tree against the active release. It shows
the public diff, affected tasks and the reference result for the selected
release. Manytask does not expose a live configuration checksum, so use the
journal to identify the active release when applying configurations through
this tool.

Run the `rollback` command with the selected manifest and `--confirm` set
to the rollback confirmation printed by that preview. The tool promotes the
saved image digest, creates a new public commit with the earlier file tree
where needed, and uploads the earlier configuration. The public Git history
is retained, and the journal records both release IDs. Retry a partial
rollback with the same command and state directory.

---

## License

See the upstream [manytask](https://github.com/manytask/manytask) repository.
