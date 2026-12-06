# Maintain a course release

Read the existing private clone, its provider, the current course configuration,
and `course-template/README.md` in the identified Manytask checkout. Keep
course-specific overrides, staged and unstaged work, student repository
history, and the previous release manifest.

## Update template files

1. Identify the previously adopted template revision from the course's notes
   or history and the requested target revision in the Manytask checkout.
   A content checksum in a generated course README identifies a snapshot
   but may need to be matched to the actual template files.
2. Compare the old and new template for the shared files and language
   profiles the course uses. Apply those changes onto the course's versions
   of the files. Use a three-way merge when the old template files are known.
   When the baseline cannot be identified, present a file-by-file proposal
   from the target template and keep instructor overrides where intent is
   unclear.
3. Keep task names, custom checker plugins, grading conditions, provider
   URLs, schedule, and credential references. Update the checker and
   template version together when the new templates use new checker options.
   Record the target template revision in teacher-maintained course notes
   after verification.
4. Use the [task validation flow](update-course.md#verify-the-proposed-changes).
   Check reference grading, an incorrect solution and both exports when the
   changes affect the runner, grading image or export.

## Prepare and apply another release

- Get the exact private commit, task cutoff with timezone, assignment branch,
  registry repository, and course API base from the approved course settings.
  Carry forward the manifest of the currently deployed release.
- The template's `.manytask-release/release.py stage-public` prepares a local
  assignment commit. Review its diff and check export privacy. Building and
  grading a local image are also local preparation. `stage-image` pushes a
  staging tag to the registry and needs permission for that registry write.
- Record the private revision, config checksum, cutoff, image digest and
  public commit with `manifest.py`. Use `release.py preview` to verify the
  reference result and public diff. Present the release ID, affected tasks
  and exact write targets to the teacher for publication approval.
- After approval, use the matching `apply --confirm` command with the
  original state directory. If interrupted, read the saved checkpoints and
  repeat the same approved operation. Do not select a different revision or
  change the target while resuming. Verify the journal, public branch and
  live grading digest after completion.

## Restore an earlier release

Use the active and selected manifests from the same course. Take the active
release from the course's release journal and check the recorded public and
image state. Run `preview-rollback` and show the affected tasks, public
diff and exact restored config and image to the teacher. With approval, use
`rollback --confirm` with that preview's confirmation. The tool records the
operation and publishes the earlier public tree in a new commit. Keep the
course's private and student histories and keep both manifests available.

## Prepare a new cohort

Use a distinct course identity and the new cohort's intended repositories,
student group or prefix, branch, calendar and credentials. Reuse course
content and plugins from an identified private revision. Recheck dates and
timezones, score settings, assignment URLs, registry paths and the Manytask
API base in both provider CI and checker configuration. Set new credentials
through the provider's secret store. Keep the earlier cohort's enrollments,
grades, Git history and release journal in its existing course. Verify the
new course's local export and reference tests before asking for publication
approval.
