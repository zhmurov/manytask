# Manytask Gravity UI pilot

From `manytask/frontend`, run `npm ci` and `npm run build` with Node 24. The build writes a Vite manifest and content-hashed assets to `manytask/static/dist/`. Build before starting the pilot and publish the full output together so the manifest and assets match.

Start Flask with `MANYTASK_GRAVITY_CATALOG=1` to opt in on the existing authenticated catalog route (`/`). Restart with the setting omitted or set to `0` to use the Jinja catalog. Flask also serves Jinja when the local manifest or its entry files are unavailable. The regular Python-only deployment can run without the assets. The development stand and comparison protocol are in the [baseline](../../plans/gravity-baseline.md).

## Gradebook experiment

After building the assets, set `MANYTASK_GRAVITY_GRADEBOOK` to a single course name on a test instance. The course's existing gradebook URL renders the experiment for that course. The Tabulator link switches the current request back, and removing the environment setting restores Tabulator for all requests.

The experiment compares a paginated table with native keyboard navigation and a small set of gradebook interactions: searching, grouped tasks, score and completion edits, grade overrides, comments and CSV. Requests use the existing server authorization and mutations through CSRF-protected web routes. Running `npm run test:e2e` exercises both editor and read-only roles using synthetic data.
