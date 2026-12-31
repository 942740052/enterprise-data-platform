import { expect, test, type Page } from '@playwright/test'

async function login(page: Page, path = '/', restricted = false) {
  await page.goto(path)
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.locator('input[name=username]').fill(restricted ? 'demo-retail' : 'demo-owner')
  await page.locator('input[name=password]').fill(restricted ? 'LocalRetail!2026' : 'LocalOwner!2026')
  await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()
  await expect(page.getByRole('navigation', { name: '主导航' })).toBeVisible()
}

test('quick navigation, history and compact layout survive workspace links and reload', async ({ page }) => {
  await login(page, '/?page=overview&filter=retail')
  const scope = page.getByLabel('总览工作空间')
  await expect(scope).toHaveValue('retail')
  await page.getByRole('button', { name: '折叠导航' }).click()
  await page.keyboard.press('Control+k')
  const search = page.getByRole('combobox', { name: '搜索页面或工作空间' })
  await expect(search).toBeFocused()
  await search.fill('qa-no-matching-destination')
  await expect(page.getByText(/没有匹配的页面/)).toBeVisible()
  await search.press('Enter')
  await expect(search).toBeFocused()
  await search.press('Escape')
  await expect(search).toBeHidden()
  await page.keyboard.press('Control+k')
  await expect(search).toHaveValue('')
  await search.fill('指标看板')
  const options = page.getByRole('dialog').getByRole('option')
  await expect(options).toHaveCount(2)
  await search.press('ArrowDown')
  await expect(options.filter({ hasText: '技术运营' })).toHaveAttribute('aria-selected', 'true')
  await search.press('Enter')
  await expect(page).toHaveURL(/page=spaces&space=techops&view=metrics$/)
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('技术运营')
  await page.reload()
  await expect(page.getByRole('button', { name: '展开导航' })).toBeVisible()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('技术运营')
  await page.getByRole('button', { name: '资产目录', exact: true }).click()
  await expect(page).toHaveURL(/view=assets$/)
  await page.goBack()
  await expect(page.getByRole('button', { name: '指标看板', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.goForward()
  await expect(page.getByRole('button', { name: '资产目录', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.setViewportSize({ width: 360, height: 780 })
  await page.getByRole('button', { name: '快速导航' }).click()
  await search.fill('excel')
  await search.press('Enter')
  await expect(page).toHaveURL(/page=sources&intake=1$/)
  await expect(page.getByRole('navigation', { name: '主导航' }).getByRole('link', { name: '数据源管理' }))
    .toBeInViewport({ ratio: 0.98 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
})

test('unauthorized pages are excluded from navigation and deep links', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 })
  await login(page, '/?page=reports', true)
  await expect(page).toHaveURL(/page=spaces$/)
  await page.getByRole('button', { name: '快速导航' }).click()
  const search = page.getByRole('combobox', { name: '搜索页面或工作空间' })
  const palette = page.getByRole('dialog', { name: '快速导航' })
  await expect(palette).not.toContainText('技术运营')
  await expect(palette).not.toContainText('报表设计')
  await search.fill('CSV')
  await expect(palette.getByRole('status')).toContainText('没有匹配的页面')
  await search.fill('零售经营')
  await search.press('Enter')
  await expect(page).toHaveURL(/page=spaces&space=retail&view=metrics$/)
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(375)
})

test('before domain pipelines are configured the overview guides imports and shows recent snapshots', async ({ page }) => {
  await page.route('**/api/v1/overview', route => route.fulfill({
    json: { asOf: new Date().toISOString(), sources: [], batches: [] },
  }))
  let uploaded = false
  await page.route('**/api/v1/intake', route => route.fulfill({ json: {
    connections: [{ id: 8, name: '业务明细 · a1b2e3f4', profile: 'csv-upload' }],
    jobs: uploaded ? [{ id: 5, connectionId: 8, sourceTable: 'upload', rowCount: 15,
      status: 'SUCCEEDED', createdAt: new Date().toISOString() }] : [],
  } }))
  await login(page)
  await expect(page.getByRole('heading', { name: /接入业务数据/ })).toBeVisible()
  uploaded = true
  await page.getByRole('button', { name: '刷新', exact: true }).click()
  const recent = page.getByRole('region', { name: '最近接入' })
  await expect(recent).toContainText('业务明细')
  await expect(recent).toContainText('15 行')
  await expect(recent).not.toContainText('a1b2e3f4')
  await page.setViewportSize({ width: 320, height: 680 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(320)
})
