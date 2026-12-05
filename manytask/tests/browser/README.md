# Manytask browser tests

Run from `manytask/` with the component development environment and
Docker available. Install browser dependencies once and start the suite.

```sh
npm ci --prefix tests/browser
npm exec --prefix tests/browser -- playwright install chromium
npm test --prefix tests/browser
```

On macOS, set `DOCKER_HOST` to the Colima Docker socket. On a headless
Linux runner use `playwright install --with-deps chromium`.

Playwright starts the test Flask application on loopback and launches a
disposable PostgreSQL container. The test application uses Manytask's
mock RMS, a browser-only login route and the real course catalog, form
and gradebook endpoints. Bootstrap and Tabulator are served to Chromium
from locked npm dependencies at the same URLs as the templates. Other
remote assets are skipped. The default local port is 5127 and can be
overridden with `MANYTASK_BROWSER_PORT`.
