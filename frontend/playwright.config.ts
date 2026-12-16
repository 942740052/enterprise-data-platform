import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './tests',
  use: {
    baseURL: process.env.APP_URL ?? 'http://localhost:5173',
    browserName: 'chromium',
    channel: process.env.BROWSER_CHANNEL,
  },
  timeout: 40_000,
})
