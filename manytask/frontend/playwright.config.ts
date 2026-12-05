import {defineConfig} from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  outputDir: '../.tmp/gravity-playwright-results',
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:8187',
    channel: process.env.MANYTASK_BROWSER_CHANNEL || undefined,
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'cd .. && PYTHONPATH=. .venv/bin/python frontend/e2e/fixture.py',
    url: 'http://127.0.0.1:8187/healthcheck',
  },
});
