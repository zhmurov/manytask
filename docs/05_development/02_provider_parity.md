# GitLab and SourceCraft parity contract

Use two disposable Manytask installations at the same commit, one per repository provider. Record the provider version or SaaS instance, organization or group ID, active plan, organization quotas, runner settings, and test roles. Mark each row independently as passed, failed, or blocked. Keep live evidence separate from documentation and local tests.

| Action and actor | GitLab integration | SourceCraft integration | Expected effect and live check | Quota or access dependency |
| --- | --- | --- | --- | --- |
| Sign in as a student or teacher | GitLab OAuth and immutable user ID | Yandex ID OAuth and SourceCraft account resolved through the Yandex Cloud identity | Sign in with an authentication login different from the repository slug, then switch accounts. Verify the Manytask user and provider identity. | OAuth configuration and two provider accounts |
| Create course space as a namespace admin | `create_namespace_group`, `create_course_group`, `create_students_group` | `GET /orgs/{org_slug}` and repository slugs scoped by course and students | Restart after a partial setup. Verify the same provider IDs and visibility. | Group or organization provisioning access |
| Create or bind private and public repositories as a course admin | `create_private_repo`, `create_public_repo`, provider project lookup | `POST /orgs/{org_slug}/repos`, `GET /repos/{org_slug}/{repo_slug}` and repository roles | Private material is visible to staff only. The public repository contains published material. Run setup again and compare both provider IDs. | Private storage and repository creation |
| Enroll a student and manage their role as a course admin | `create_project` and group membership | Repository creation, organization invites and repository roles by immutable user ID | Accept the invite, clone as student, then remove the role and verify loss of access. Repeat after an injected role-assignment failure. | Organization invitation and repository role permissions |
| Publish and update material as a teacher | Checker export plus shared Git history | Checker export plus shared Git history | Install a first release in a new student repository and fetch a second as an ordinary Git update. Inspect it for private tests and solutions. | Git, storage and CI quotas |
| Protect a course branch as a repository admin | `ensure_project_settings` and protected branch API | `.sourcecraft/branches.yaml` or organization policy | A developer cannot push directly to the protected branch. A permitted pull request still merges. Record the effective permission. | Confirm the private branch-policy entitlement on the active plan. |
| Submit code as a student while the runner is stopped | Authenticated repository push webhook and exact SHA capture | Signed `repository.push` and exact SHA capture | Observe a submission and independent snapshot before any workflow reports. Delete the branch and download the same source tree. | Webhook administration, repository read access and archive capacity |
| Check a submission as trusted CI | GitLab pipelines and the Manytask report API | SourceCraft dispatcher, private grading, and the Manytask report API | Run successful and failing attempts. Report result, stage and run link. Redelivery yields one score and archive per attempt. | CI minutes, parallel processes and secret visibility |
| Review as a teacher and as the reviewer bot | GitLab merge requests, pipelines, notes and labels | SourceCraft pull requests, exact-SHA CI status, comments and labels | A teacher command produces a score once. A student command cannot score. The bot edits its own comment and preserves teacher comments. | Repository permissions and a distinct reviewer account |
| Finish and close a course as a course admin | Manytask status and an explicit provider resource action | Manytask status and an explicit repository action | New scores stop after finish. Preserve the organization and linked repositories. Verify history access and the supported archive behavior. | Resource ownership and archive retention |

## Push delivery and revision capture

The SourceCraft OpenAPI describes `repository.push` as a Git push event with one ref update, `ref_update.before_sha` and `ref_update.after_sha`, a repository ID and a pusher. The webhook configuration and CI trigger are separate mechanisms. SourceCraft signs the exact request body with HMAC-SHA256 and sends `X-Src-Event`, `X-Src-Event-ID` and `X-Src-Signature`. Select one push event family to avoid counting the same activity in `repository.refs_update` as well. A CI run feed only describes pushes that started a run.

1. Configure a signed webhook and stop the student runner. Retain the receiver time, event ID, repository ID, pusher ID, ref and SHA.
2. Push a known commit to a new branch. Verify delivery and capture of that exact SHA while the runner remains stopped.
3. Replace the ref, then delete it. Compare the archived tree against `git ls-tree -r <expected SHA>` and verify the checksum of the downloaded snapshot.
4. Redeliver the signed event, then send a separate push to the same SHA. Verify deduplication by event identity and distinct attempts where the provider delivers distinct push events.
5. Interrupt the webhook receiver and record provider retry or delivery-history behavior. Compare results with reconciliation. Keep the row blocked if the receiver misses an event or cannot pin its SHA before the ref disappears.

Delivery with a stopped runner, fetchability after ref replacement, and retention of unreachable objects require a live organization. The webhook documentation establishes neither an object-retention period nor complete recovery of missed deliveries.

## Provider limits

For SourceCraft, read the organization's quotas via `GET /orgs/{org_slug}/quotas` and check its published plan for private storage, CI minutes, concurrent runs and availability of private branch policies. On GitLab, record storage and runner quotas on the target installation. For self-managed GitLab, record its configured repository and webhook limits.

- [SourceCraft OpenAPI](https://sourcecraft.dev/portal/docs/ru/api)
- [SourceCraft webhook configuration and signature headers](https://sourcecraft.dev/portal/docs/ru/sourcecraft/concepts/webhooks)
- [SourceCraft branch policy setup](https://sourcecraft.dev/portal/docs/ru/sourcecraft/operations/branch-policies)
- [SourceCraft pricing](https://sourcecraft.dev/portal/docs/ru/sourcecraft/pricing)
- [GitLab webhook events](https://docs.gitlab.com/user/project/integrations/webhook_events/)
- [GitLab quotas](https://docs.gitlab.com/user/storage_usage_quotas/)

## SourceCraft course closure

Archive the course from its management page. Manytask moves the course to Finished and preserves grades, historical submission snapshots and repository access. The published SourceCraft REST schema has no repository archive operation. SourceCraft repositories remain available under their existing roles until explicitly changed.

The course page offers a separate permanent action for a private repository created by Manytask. Confirm its full path. The provider ID, organization, private visibility and original provisioning marker must still match. Course shutdown preserves the organization, public and student repositories, and any externally linked private repository. A repository created before ownership was recorded needs independent verification by its administrators.
## SourceCraft branch protection

Add the following to the repository's `.sourcecraft/branches.yaml` on its default branch, or apply the equivalent organization policy with a repository administrator.

```yaml
branch_protection:
  policies:
    - target: default_branch
      rules:
        - prevent_force_push
        - prevent_non_pr_changes
        - prevent_deletion
```

As a student developer, attempt a direct push and force push. Both must fail. Open a pull request and merge it with an authorized account. Review the effective policies in SourceCraft, especially if an organization policy or an approved release account bypass applies. Private repository policies require a paid subscription. Manytask course settings do not translate GitLab access levels into SourceCraft policies.

- [SourceCraft branch policy setup](https://sourcecraft.dev/portal/docs/en/sourcecraft/operations/branch-policies)
- [SourceCraft pricing](https://sourcecraft.dev/portal/docs/ru/sourcecraft/pricing)

## Shared acceptance scenario

Deploy GitLab and SourceCraft using the same Manytask, checker and MR reviewer revisions. Use the same mixed course reference and enable the Python, C++, Bash, Go and Rust profiles on both installations. Give each operator the role stated below. Repeat the submission and review steps for every profile.

1. As a namespace administrator, create the course and configure its private grader, then set the default branch and publish the first release as a teacher. Record the private and public repository IDs, release SHA, visibility and CI reference.
2. As a student, enroll, accept any invitation, and make the first local checkout. Verify that private tests and reference solutions are absent. Push one failing solution and one passing solution. As a teacher, compare the scores, failure stage, links, event IDs, and stored revisions against the actual grading runs.
3. Stop the student runner and repeat the [push delivery and revision capture](#push-delivery-and-revision-capture) procedure. Record event IDs and SHA-256 checksums. Download a snapshot as the student and a course administrator; verify a different student cannot download it.
4. As a teacher, publish the second release. The student's normal Git update must deliver it without unrelated history. Demonstrate that enrolled users and grades stay linked through the update. Roll back using the teacher publication workflow and verify the resulting revision.
5. Create a pull request from the student solution. Use the reviewer to check changed files and CI status, publish a review result, and apply reviewer labels. Attempt a score command from the student and another from the teacher. Replay the teacher command and verify the same grade without a duplicate score.
6. Revoke repository access and confirm that the verified student account loses access. Retry a failed access change and restore access. Finish the course and confirm that a new report is refused while the historical snapshots remain available.
7. Compare retained signed deliveries with the history and archive. Repair a deliberately missing archive when the original revision is still available. Keep a distinct result for missing or unretained deliveries.

Capture a result in every cell. Each result references the provider course, release and push IDs, exact revision, run URL, archive checksum, and reviewer comment ID. For blocked cells also record the provider's limitation or missing setup.

| Profile | GitLab | SourceCraft |
| --- | --- | --- |
| Python | Pending same-revision run | Requires a disposable organization |
| C++ | Pending same-revision run | Requires a disposable organization |
| Bash | Pending same-revision run | Requires a disposable organization |
| Go | Pending same-revision run | Requires a disposable organization |
| Rust | Pending same-revision run | Requires a disposable organization |

Run `make test-e2e` from the web component for the GitLab lifecycle fixture when its disposable stack is provisioned. The fixture evidence covers its project and workflow only. Use the same acceptance steps against the SourceCraft test organization, including live branch enforcement and secret and result-artifact isolation. Keep all pending cells open until their provider evidence is available.
