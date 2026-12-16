import { expect, test } from '@playwright/test'

test('keeps workspace data behind authentication', async ({ request }) => {
  const health = await request.get('/actuator/health')
  expect(health.ok()).toBeTruthy()
  expect(await health.json()).toEqual({ status: 'UP' })

  const workspaces = await request.get('/api/v1/workspaces')
  expect(workspaces.status()).toBe(401)
  expect((await request.post('/api/v1/metrics/query', { data: {} })).status()).toBe(401)
})

for (const account of [
  { username: 'demo-owner', password: 'LocalOwner!2026', spaces: ['零售经营', '技术运营'], paid: '¥250.00', orderCount: '2' },
  { username: 'demo-retail', password: 'LocalRetail!2026', spaces: ['零售经营'], paid: '¥170.00', orderCount: '1' },
]) {
  test(`${account.username} sees only assigned workspaces and stores`, async ({ page }) => {
    await page.goto('/')
    await page.getByRole('button', { name: '登录数据中台' }).click()
    await page.getByLabel(/username|用户名/i).fill(account.username)
    await page.locator('input[name="password"]').fill(account.password)
    await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()

    const workspaces = page.getByRole('list', { name: '已授权工作空间' })
    await expect(workspaces.getByRole('heading')).toHaveText(account.spaces)
    await expect(page.getByText(account.username)).toBeVisible()

    const nextQuery = page.waitForRequest((request) => request.url().endsWith('/api/v1/metrics/query'))
    await workspaces.getByRole('listitem').filter({ hasText: '零售经营' }).getByRole('button').click()
    const authenticatedQuery = await nextQuery
    const totals = page.getByLabel('区间合计')
    await expect(totals.locator('dd')).toHaveText([
      account.paid, '¥30.00', account.spaces.length === 2 ? '¥220.00' : '¥140.00', account.orderCount,
    ])
    await expect(page.getByRole('img', { name: /实付额的按日趋势/ })).toBeVisible()
    await page.getByLabel('图表指标').selectOption('net_receipts@1')
    await expect(page.getByRole('img', { name: /净收款的按日趋势/ })).toBeVisible()
    const storeFilter = page.getByRole('combobox', { name: '门店', exact: true })
    if (account.username === 'demo-owner') {
      await storeFilter.selectOption('A')
      await page.getByRole('button', { name: '查询' }).click()
      await expect(totals.locator('dd')).toHaveText(['¥170.00', '¥30.00', '¥140.00', '1'])
    } else {
      await expect(storeFilter.getByRole('option', { name: '门店 B' })).toHaveCount(0)
      const { authorization } = authenticatedQuery.headers()
      const forbidden = await page.request.post('/api/v1/metrics/query', {
        headers: { authorization },
        data: { ...authenticatedQuery.postDataJSON(), filters: { store_id: ['B'] } },
      })
      expect(forbidden.status()).toBe(403)
    }
    await expect(page.getByRole('row', { name: /2026-11-02/ })).toContainText('¥-10.00')
    await page.setViewportSize({ width: 390, height: 844 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
    await expect(page.getByRole('table', { name: '按日明细' })).toBeVisible()

    const incomplete = await page.request.post('/api/v1/metrics/query', {
      headers: { authorization: authenticatedQuery.headers().authorization },
      data: { ...authenticatedQuery.postDataJSON(), dateRange: { from: '2026-10-31', to: '2026-11-02' } },
    })
    expect(incomplete.ok()).toBeTruthy()
    expect(await incomplete.json()).toMatchObject({
      coverage: { status: 'NOT_READY', missingDates: ['2026-10-31'] },
      totals: null,
    })

    if (account.username === 'demo-owner') {
      await page.getByRole('button', { name: '返回工作空间' }).click()
      await page.getByRole('listitem').filter({ hasText: '技术运营' }).getByRole('button').click()
      await expect(page.getByLabel('区间合计').locator('dd')).toHaveText(['4', '3', '560.00 分钟'])
      await page.getByRole('combobox', { name: '团队', exact: true }).selectOption('X')
      await page.getByRole('button', { name: '查询' }).click()
      await expect(page.getByLabel('区间合计').locator('dd')).toHaveText(['3', '2', '825.00 分钟'])
    } else {
      const forbiddenTechops = await page.request.post('/api/v1/metrics/query', {
        headers: { authorization: authenticatedQuery.headers().authorization },
        data: {
          ...authenticatedQuery.postDataJSON(), workspaceId: 'techops', datasetId: 'ticket_day',
          metrics: ['tickets_created@1'], filters: { team_id: ['X'] },
        },
      })
      expect(forbiddenTechops.status()).toBe(403)
    }
  })
}
