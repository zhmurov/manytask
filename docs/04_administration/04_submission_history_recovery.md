# Recover submission history

Manytask stores the course roster, delivery keys, attempts, scores and snapshot checksums in
PostgreSQL. The private S3-compatible archive holds the ZIP objects under `submissions/v1/`.
A backup must include both stores from the same recovery window.

## Exercise recovery on a pilot course

1. Set `MANYTASK_SUBMISSION_WRITE_COURSES` to the pilot course slug. Configure a private archive
   and the trusted GitLab push and report adapters. Submit a synthetic test revision and
   complete one check. Capture the push event ID, the attempt ID and the expected score.
2. Run `flask api reconcile-gitlab-submissions COURSE PROJECT_ID HOOK_ID`. A recent event
   with a verified object should report `complete`. Save the output in the private recovery
   evidence directory. Run `flask api verify-submission-backup COURSE` and retain the output
   as the checksum inventory.
3. Set `MANYTASK_SUBMISSION_WRITE_COURSES` to an explicitly empty value and reload the app.
   Pause the trusted coordinator and allow in-flight archive requests to finish.
   Verify that an enrolled student can still download the existing snapshot.
4. Back up PostgreSQL and copy every archive object referenced by the checksum inventory.
   Retain object keys, encryption and private access controls throughout the transfer.
   Use separate PostgreSQL connection services and buckets for the source and drill.

   ```bash
   PGSERVICE=manytask-backup pg_dump --format=custom --file=manytask.dump
   PGSERVICE=manytask-restore pg_restore --exit-on-error --single-transaction \
     --no-owner --no-privileges --dbname=restore_drill manytask.dump
   ```

5. Point an isolated Manytask instance at the restored database and copied archive bucket.
   Keep the write allowlist empty. Run `flask api verify-submission-backup COURSE` and compare
   its output with the source inventory. A ready snapshot passes only if its restored bytes
   match the checksum in the database. A missing, corrupt or inaccessible object fails the
   verification command.
6. Confirm that the pilot student's attempt, admission time, recorded score and ZIP download
   match the source. Record the backup identifier, object inventory, restore duration, and
   any unavailable revisions. Retest the pilot before returning it to the write allowlist.

## Retention and deletion

Agree the retention window with the course owner and apply it to the live journal, object
archive and backup copies. Before retiring a course, inventory its snapshot keys. Follow
the approved deletion process for both PostgreSQL records and S3 objects or object versions,
and confirm when copies in backup retention expire. Deleting a database record cannot
remove an object from a separately configured bucket.
