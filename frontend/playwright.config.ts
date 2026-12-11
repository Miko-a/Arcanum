import { defineConfig } from '@playwright/test';
export default defineConfig({
  testDir: './tests', workers: 1,
  use: { baseURL: 'http://localhost:3100', browserName: 'chromium', launchOptions: { channel: 'msedge' } },
  webServer: [
    { command: '..\\.venv\\Scripts\\python.exe ..\\backend_db_parser\\tests_app\\serve_auth_e2e.py', url: 'http://localhost:8100/docs', reuseExistingServer: false },
    { command: 'npm.cmd run dev -- --port 3100', url: 'http://localhost:3100/login', env: { NEXT_PUBLIC_API_URL: 'http://localhost:8100' }, reuseExistingServer: false, timeout: 120000 },
  ],
});
