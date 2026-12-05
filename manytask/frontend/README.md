# Manytask Gravity UI pilot

From `manytask/frontend`, run `npm ci` and `npm run build` with Node 24. The build writes a Vite manifest and content-hashed assets to `manytask/static/dist/`. Build before starting the pilot and publish the full output together so the manifest and assets match.

Start Flask with `MANYTASK_GRAVITY_CATALOG=1` to opt in on the existing authenticated catalog route (`/`). Restart with the setting omitted or set to `0` to use the Jinja catalog. Flask also serves Jinja when the local manifest or its entry files are unavailable. The regular Python-only deployment can run without the assets. The development stand and comparison protocol are in the [baseline](../../plans/gravity-baseline.md).
