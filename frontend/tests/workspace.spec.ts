import { expect, test } from '@playwright/test'

test('keeps workspace data behind authentication', async ({ request }) => {
  const health = await request.get('/actuator/health')
  expect(health.ok()).toBeTruthy()
  expect(await health.json()).toEqual({ status: 'UP' })

  const workspaces = await request.get('/api/v1/workspaces')
  expect(workspaces.status()).toBe(401)
  expect((await request.post('/api/v1/metrics/query', { data: {} })).status()).toBe(401)
  expect((await request.get('/api/v1/pipeline-runs?workspaceId=retail')).status()).toBe(401)
  expect((await request.get('/api/v1/quality/results?workspaceId=retail')).status()).toBe(401)
  expect((await request.get('/api/v1/releases?workspaceId=retail')).status()).toBe(401)
  expect((await request.get('/api/v1/backfills?workspaceId=retail')).status()).toBe(401)
  expect((await request.get('/api/v1/assets?workspaceId=retail')).status()).toBe(401)
  expect((await request.get('/api/v1/overview')).status()).toBe(401)
  expect((await request.post('/api/v1/datasets/trade_day/rollback', { data: {} })).status()).toBe(401)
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
    const queryResult = await (await authenticatedQuery.response())!.json()
    expect(queryResult.coverage).toEqual({ status: 'STALE', staleReason: 'SOURCE_LAG', missingDates: [] })
    await expect(page.getByText('数据已过期')).toBeVisible()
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
      await expect(page.getByRole('button', { name: '批次运维' })).toHaveCount(0)
      await expect(page.getByRole('button', { name: '质量中心' })).toHaveCount(0)
      await expect(page.getByRole('button', { name: '发布管理' })).toHaveCount(0)
      await expect(page.getByRole('button', { name: '资产目录' })).toHaveCount(0)
      await expect(page.getByRole('link', { name: '数据源管理' })).toHaveCount(0)
      await expect(page.getByRole('link', { name: '任务编排' })).toHaveCount(0)
      await expect(page.getByRole('link', { name: '监控大屏' })).toHaveCount(0)
      expect((await page.request.get('/api/v1/overview', { headers: { authorization } })).status()).toBe(403)
      for (const path of ['releases', 'operations', 'backfills', 'assets', 'overview']) {
        expect((await page.request.get(`/api/v1/${path}?workspaceId=retail`, {
          headers: { authorization },
        })).status()).toBe(403)
      }
      expect((await page.request.post('/api/v1/datasets/trade_day/rollback', {
        headers: { authorization, 'Idempotency-Key': crypto.randomUUID() },
        data: { workspaceId: 'retail', expectedReleaseId: 1, expectedRevision: 1, targetReleaseId: 2, reason: 'test' },
      })).status()).toBe(403)
      expect((await page.request.get('/api/v1/quality/results?workspaceId=retail', {
        headers: { authorization },
      })).status()).toBe(403)
      const forbiddenRuns = await page.request.get('/api/v1/pipeline-runs?workspaceId=retail', {
        headers: { authorization },
      })
      expect(forbiddenRuns.status()).toBe(403)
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
      coverage: { status: 'NOT_READY', staleReason: null, missingDates: ['2026-10-31'] },
      totals: null,
    })

    if (account.username === 'demo-owner') {
      await page.getByRole('button', { name: '资产目录' }).click()
      const lineage = page.getByRole('article', { name: '指标血缘' })
      await expect(lineage).toContainText('trade_metric_events')
      await expect(lineage).toContainText('refunds')
      await expect(lineage).toContainText('payments')
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
      await page.setViewportSize({ width: 1440, height: 960 })
      if (process.env.PREVIEW_DIR) await page.screenshot({ path: process.env.PREVIEW_DIR + '/catalog.jpg', fullPage: true })
      await page.getByLabel('搜索资产').fill('paid_amount')
      await expect(lineage).not.toContainText('refunds')
      await expect(lineage).toContainText('paid_amount@1')
      await lineage.getByRole('button', { name: /质量报告/ }).click()
      await expect(page.getByRole('article', { name: '规则检查结果' })).toContainText('4 / 4 项通过')
      await page.setViewportSize({ width: 390, height: 844 })
      await page.getByRole('button', { name: '批次运维' }).click()
      const latestSync = page.getByLabel('批次列表').getByRole('listitem').first()
      await expect(latestSync).toContainText('增量同步')
      await expect(latestSync).toContainText(/入仓位点\s*\d+ → \d+/)
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
      await latestSync.getByRole('button', { name: '查看质量报告' }).click()
      const report = page.getByRole('article', { name: '规则检查结果' })
      await expect(report).toContainText('4 / 4 项通过')
      await expect(report).toContainText('门店日交易对账')
      await page.getByRole('button', { name: '查看全部报告' }).click()
      await page.getByLabel('仅看异常').check()
      await expect(report).toContainText('累计退款不超过实付')
      await expect(report).toContainText('未通过 · 1 条')
      await expect(report).toContainText('未执行')
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
      await page.getByRole('button', { name: '返回工作空间' }).click()
      await page.getByRole('listitem').filter({ hasText: '技术运营' }).getByRole('button').click()
      await expect(page.getByLabel('区间合计').locator('dd')).toHaveText(['4', '3', '560.00 分钟'])
      await page.getByRole('combobox', { name: '团队', exact: true }).selectOption('X')
      await page.getByRole('button', { name: '查询' }).click()
      await expect(page.getByLabel('区间合计').locator('dd')).toHaveText(['3', '2', '825.00 分钟'])
      await page.getByRole('button', { name: '资产目录' }).click()
      await expect(lineage).toContainText('ticket_metric_events')
      await expect(lineage).toContainText('平均解决时长')
      await expect(lineage).not.toContainText('payments')
      await page.getByRole('button', { name: '质量中心' }).click()
      await expect(report).toContainText('3 / 3 项通过')
      await page.getByLabel('仅看异常').check()
      await expect(report).toContainText('解决时间不早于创建时间')
      await expect(report).toContainText('未通过 · 1 条')
      await page.getByRole('button', { name: '批次运维' }).click()
      await expect(page.getByRole('heading', { name: '批次历史' })).toBeVisible()
      await expect(latestSync).toContainText('分区快照')
      await expect(latestSync).toContainText('读取 4 条')
      await page.getByLabel('运行状态').selectOption('FAILED')
      await expect(page.getByLabel('批次列表').getByText('文件行数与清单不一致。', { exact: false }).first()).toBeVisible()

      const headers = { authorization: authenticatedQuery.headers().authorization }
      const qualityEndpoint = '/api/v1/quality/results?workspaceId=techops&limit=1'
      const results = await page.request.get(qualityEndpoint, { headers })
      expect(results.ok()).toBeTruthy()
      const quality = await results.json()
      expect(quality.batches).toHaveLength(1)
      expect(quality.batches[0].checks).toHaveLength(3)
      expect(quality.batches[0].projectDigest).toMatch(/^[0-9a-f]{64}$/)
      expect(quality.nextBefore).toBe(quality.batches[0].batchId)
      const prior = await page.request.get(`${qualityEndpoint}&before=${quality.nextBefore}`, { headers })
      expect((await prior.json()).batches[0].batchId).toBeLessThan(quality.nextBefore)
      const cross = await page.request.get(
        `/api/v1/quality/results?workspaceId=retail&batchId=${quality.nextBefore}`, { headers },
      )
      expect(await cross.json()).toEqual({ batches: [], nextBefore: null })
      expect((await page.request.get(`${qualityEndpoint}&before=0`, { headers })).status()).toBe(400)
      expect((await page.request.get('/api/v1/pipeline-runs?workspaceId=retail&limit=101', { headers })).status()).toBe(400)
      expect((await page.request.get('/api/v1/unknown', { headers })).status()).toBe(403)
      expect((await page.request.get('/api/v1/quality/results?workspaceId=unknown', { headers })).status()).toBe(403)
      const issues = await (await page.request.get(`${qualityEndpoint}&onlyIssues=true`, { headers })).json()
      expect(issues.batches[0].checks).toHaveLength(3)
      expect(issues.batches[0].checks[0]).toEqual({
        ruleCode: 'ticket_resolution_order', ruleName: '解决时间不早于创建时间',
        guidance: expect.any(String), outcome: 'FAIL', failures: 1,
      })
      const runEndpoint = '/api/v1/pipeline-runs?workspaceId=techops&limit=1'
      const first = await page.request.get(runEndpoint, { headers })
      expect(first.ok()).toBeTruthy()
      const firstPage = await first.json()
      expect(firstPage.runs).toHaveLength(1)
      expect(firstPage.runs[0].datasetId).toBe('ticket_day')
      expect(firstPage.nextBefore).toBe(firstPage.runs[0].batchId)
      expect(firstPage.runs[0]).not.toHaveProperty('sourceReference')
      expect(firstPage.runs[0]).not.toHaveProperty('ingestDigest')
      expect(firstPage.runs[0]).not.toHaveProperty('sourceEpoch')
      expect(firstPage.runs[0]).toMatchObject({
        syncMode: 'partition_snapshot', inputRows: 4, lowerRevision: null, upperRevision: null,
      })
      const second = await page.request.get(`${runEndpoint}&before=${firstPage.nextBefore}`, { headers })
      expect(second.ok()).toBeTruthy()
      expect((await second.json()).runs[0].batchId).toBeLessThan(firstPage.nextBefore)
      expect((await page.request.get('/api/v1/pipeline-runs?workspaceId=unknown', { headers })).status()).toBe(403)
      const failedBuilds = await page.request.get(
        '/api/v1/pipeline-runs?workspaceId=retail&status=FAILED', { headers },
      )
      expect(failedBuilds.ok()).toBeTruthy()
      expect((await failedBuilds.json()).runs).toEqual(expect.arrayContaining([
        expect.objectContaining({ diagnosticCode: 'DBT_TEST_FAILED', syncMode: 'incremental', inputRows: 1 }),
      ]))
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
