# Maintain tasks and deadlines

Work in the local private clone specified by the teacher. Read the applicable
repository instructions and inspect the branch, status, staged changes and
unstaged changes. Check the existing `.manytask.yml`, `.checker.yml`, group
config, affected task configs, CI, and any plugins the affected task uses.
Treat the checkout as the course's working version and use `course-template`
for examples.

Keep edits within the requested task or schedule. Preserve local changes,
history, the configured export filters, test commands, score reporting, and
custom plugins. If the requested change overlaps a teacher's edit, integrate
it locally when the intent is clear. Leave contested choices to the teacher.
For a preview-only request, work in a disposable copy with the relevant local
edits and show the proposed diff.

## Add or edit a task

- Follow the existing language group's solution, stub, and test conventions.
  Add a reference solution, student stub, public tests and private tests when
  creating a new task. Compare both a passing and a known incorrect solution.
- Add a unique task name to the appropriate group in `.manytask.yml` with
  the supplied score and date settings. The schedule name must match the
  `.task.yml` folder or the entry in `.tasks.yml`.
- For several tasks in one folder, use a single `.tasks.yml`, declare each
  task's own editable files, and check its public and private pipeline names.
  An older course may select shared-folder tasks through `allow_change`.
  Keep its behavior unless the installed checker supports `check_on_change`
  and a selection change was requested.
- Keep existing task names for content and display changes. For a requested
  rename, first show the old and new names, the affected score records,
  submission history where available, and links or CI rules that use the old
  name. Confirm the plan for existing results before renaming a released task.
  A new name in configuration alone cannot migrate those results.

## Change a deadline

Locate the exact schedule group and preserve the course timezone and deadline
type. Show the previous and proposed timestamps with the timezone, the tasks
in that group, and any intermediate deadline steps affected by the change.
Group dates apply to all tasks in the group. When the request singles out a
task in a shared group, explain the affected group before changing its dates
or moving that task.

## Verify the proposed changes

Review the scoped local diff and check that the teacher's existing changes
are still present. From the private repository root, run `checker validate .`
and `checker check . . --task <TASK_NAME>` for each affected task that has
reference code. For shared folders, check affected tasks individually and
together when their implementations depend on one another.

Export to a new disposable folder with `checker export . <DISPOSABLE_FOLDER>`
and inspect the public file diff. Verify that students receive the stubs and
public tests and that reference solutions and private tests stay private.
Report the changed files, the tests actually run and any unresolved deadline,
score or release decision. A request to prepare a change authorizes local
work. Commit, push or publish only with the teacher's approval for that action.
