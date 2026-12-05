import {defineConfig} from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  outputDir: '../.tmp/gravity-playwright-results',
  workers: 1,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:8187',
    channel: process.env.MANYTASK_BROWSER_CHANNEL || undefined,
    connectOptions: process.env.MANYTASK_BROWSER_WS
      ? {wsEndpoint: process.env.MANYTASK_BROWSER_WS, exposeNetwork: '<loopback>'}
      : undefined,
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command: 'cd .. && PYTHONPATH=. .venv/bin/python frontend/e2e/fixture.py',
      url: 'http://127.0.0.1:8187/healthcheck',
    },
    {
      command: 'cd .. && PYTHONPATH=. .venv/bin/python frontend/e2e/fixture.py',
      env: {MANYTASK_FIXTURE_PORT: '8188', MANYTASK_GRAVITY_CATALOG: '1'},
      url: 'http://127.0.0.1:8188/healthcheck',
    },
    {
      command: 'cd .. && PYTHONPATH=. .venv/bin/python frontend/e2e/fixture.py',
      env: {MANYTASK_FIXTURE_PORT: '8190', MANYTASK_GRAVITY_GRADEBOOK: 'frontend'},
      url: 'http://127.0.0.1:8190/healthcheck',
    },
  ],
});
