import { expect, test } from '@playwright/test'

test('keeps workspace data behind authentication', async ({ request }) => {
  const health = await request.get('/actuator/health')
  expect(health.ok()).toBeTruthy()
  expect(await health.json()).toEqual({ status: 'UP' })

  const workspaces = await request.get('/api/v1/workspaces')
  expect(workspaces.status()).toBe(401)
})

for (const account of [
  { username: 'demo-owner', password: 'LocalOwner!2026', spaces: ['零售经营', '技术运营'] },
  { username: 'demo-retail', password: 'LocalRetail!2026', spaces: ['零售经营'] },
]) {
  test(`${account.username} sees only assigned workspaces after sign-in`, async ({ page }) => {
    await page.goto('/')
    await page.getByRole('button', { name: '登录数据中台' }).click()
    await page.getByLabel(/username/i).fill(account.username)
    await page.getByLabel('Password', { exact: true }).fill(account.password)
    await page.getByRole('button', { name: 'Sign In' }).click()

    const workspaces = page.getByRole('list', { name: '已授权工作空间' })
    await expect(workspaces.getByRole('heading')).toHaveText(account.spaces)
    await expect(page.getByText(account.username)).toBeVisible()
  })
}
