const path = require('node:path');
const {defineConfig} = require('@playwright/test');

const port = process.env.MANYTASK_BROWSER_PORT || '5127';
const baseURL = `http://127.0.0.1:${port}`;

module.exports = defineConfig({
    testDir: '.',
    testMatch: '**/*.spec.cjs',
    workers: 1,
    outputDir: '../../.tmp/browser-results',
    use: {
        baseURL,
        browserName: 'chromium',
        trace: 'retain-on-failure',
    },
    webServer: {
        command: '.venv/bin/python -m tests.browser.server',
        cwd: path.resolve(__dirname, '../..'),
        env: {
            MANYTASK_BROWSER_PORT: port,
            TESTCONTAINERS_RYUK_DISABLED: 'true',
        },
        url: `${baseURL}/healthcheck`,
        timeout: 120_000,
        reuseExistingServer: false,
        gracefulShutdown: {signal: 'SIGTERM', timeout: 5000},
    },
});
