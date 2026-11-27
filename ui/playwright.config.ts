import { defineConfig, devices } from '@playwright/test';
import { fileURLToPath } from 'node:url';

// diylm smoke config: runs only tests/smoke.spec.ts against the Python mock server.
// The OpenFlight e2e suite in tests/e2e targets OpenFlight's own backend and is not run here.
const PORT = 8099;
const BASE_URL = `http://localhost:${PORT}`;
const REPO_ROOT = fileURLToPath(new URL('..', import.meta.url));

export default defineConfig({
  testDir: './tests',
  testMatch: 'smoke.spec.ts',
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  use: { baseURL: BASE_URL },
  webServer: {
    command: `uv run python -m diylm.server --mock --port ${PORT} --ui-dir ui/dist`,
    url: `${BASE_URL}/healthz`,
    reuseExistingServer: false,
    cwd: REPO_ROOT,
  },
  projects: [
    {
      name: 'smoke',
      use: {
        ...devices['Desktop Chrome'],
        launchOptions: process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {},
      },
    },
  ],
});
