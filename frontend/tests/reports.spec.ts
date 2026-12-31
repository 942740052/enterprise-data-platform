import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { expect, test, type Page } from '@playwright/test'

async function login(page: Page, user: string, password: string) {
  await page.goto('/')
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.getByLabel(/username|用户名/i).fill(user)
  await page.locator('input[name=password]').fill(password)
  const response = page.waitForResponse(r => r.url().endsWith('/api/v1/workspaces'))
  await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()
  return { authorization: (await response).request().headers().authorization }
}

const root = '/api/v1/reports'

test('report sources and previews require both administration permissions', async ({ page }) => {
  expect((await page.request.get(root)).status()).toBe(401)
  const headers = await login(page, 'demo-reviewer', 'LocalReview!2026')
  await expect(page.getByRole('link', { name: '报表设计' })).toHaveCount(0)
  for (const suffix of ['', '/sources/1'])
    expect((await page.request.get(root + suffix, { headers })).status()).toBe(403)
  for (const suffix of ['', '/preview', '/1/archive'])
    expect((await page.request.post(root + suffix, { headers, data: {} })).status()).toBe(403)
})

test('build, join, preview, save, re-open, export and archive a private report', async ({ page }) => {
  test.skip(process.env.COMPOSE_PROJECT_NAME !== 'platform-sql-acceptance' ||
    process.env.APP_URL !== 'http://localhost:5198', 'Disposable stack only')
  test.setTimeout(85000)
  await page.setViewportSize({ width: 1440, height: 1060 })
  const headers = await login(page, 'demo-owner', 'LocalOwner!2026')
  const suffix = randomUUID().slice(0, 8)
  const name = '区域销售汇总 ' + suffix
  const post = (path: string, data: object) => page.request.post(root + path, { headers, data })
  const upload = async (label: string, csv: string) => {
    const saved = await page.request.post('/api/v1/intake/files', {
      headers, multipart: {
        requestKey: randomUUID(), name: label + suffix,
        file: { name: 'sheet.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) },
      },
    })
    expect(saved.ok(), await saved.text()).toBe(true)
    const { id } = await saved.json()
    await expect.poll(async () => {
      const { jobs } = await (await page.request.get('/api/v1/intake', { headers })).json()
      return jobs.find((job: { id: number }) => job.id === id)?.status
    }, { timeout: 18000 }).toBe('SUCCEEDED')
    return id
  }
  const lookup = await upload('门店区域', '门店,区域\nA,华东\nB,华北\n')
  const jobId = await upload('销售明细', '门店,销售金额,订单\nA,25,订单1\nA,11,订单2\nB,30,订单3\n')
  const sample = {
    jobId, dimension: 'column_1', chart: 'BAR', followLatest: false,
    metrics: [{ name: '销售额', op: 'SUM', field: 'column_2' }],
  }
  for (const invalid of [
    { ...sample, dimension: 'sku' },
    { ...sample, metrics: [{ name: '合计', op: 'SUM', field: 'column_1' }] },
    { ...sample, metrics: [] },
    { ...sample, metrics: [...sample.metrics, ...sample.metrics] },
  ]) expect((await post('/preview', invalid)).status()).toBe(400)
  expect((await post('/preview', { ...sample, followLatest: true })).status()).toBe(404)
  expect((await post('/preview', { ...sample, join: { jobId, key: 'column_1', foreignKey: 'column_1' } })).status()).toBe(422)

  await page.getByRole('link', { name: '报表设计' }).click()
  const studio = page.getByRole('region', { name: '报表设计', exact: true })
  await expect(studio.getByLabel('主表快照')).toHaveValue(String(jobId))
  await studio.getByLabel('关联表快照').selectOption(String(lookup))
  await studio.getByLabel('分组字段').selectOption('lookup.column_2')
  await studio.getByLabel('计算方式 1').selectOption('SUM')
  await studio.getByLabel('指标字段 1').selectOption('column_2')
  await studio.getByLabel('指标名称 1').fill('销售额')
  await studio.getByLabel('报表名称').fill(name)
  await studio.getByRole('button', { name: '预览报表' }).click()
  const table = studio.getByRole('table', { name: '报表聚合结果' })
  await expect(table.getByRole('row').filter({ hasText: '华东' })).toContainText('36')
  await expect(table.getByRole('row').filter({ hasText: '华北' })).toContainText('30')
  await studio.getByRole('button', { name: '折线图' }).click()
  await expect(studio.getByRole('img', { name: /折线图/ })).toBeVisible()
  const saved = page.waitForResponse(r => r.url().endsWith(root) && r.request().method() === 'POST')
  await studio.getByRole('button', { name: '保存报表' }).click()
  const { id, definition } = await (await saved).json()
  expect(definition.join.jobId).toBe(lookup)
  await expect(studio.getByRole('status')).toContainText('已保存')
  expect((await post('', { id, revision: 13, definition, name })).status()).toBe(409)
  await studio.getByRole('button', { name: '新建', exact: true }).click()
  await studio.getByLabel('我的报表').selectOption(String(id))
  await expect(table.getByRole('row').filter({ hasText: '华东' })).toContainText('36')
  await expect(studio.getByRole('button', { name: '折线图' })).toHaveAttribute('aria-pressed', 'true')
  await studio.getByRole('button', { name: '柱状图' }).click()
  await expect(studio.getByRole('img', { name: /柱状图/ })).toBeVisible()
  if (process.env.PREVIEW_DIR) await page.screenshot({ path: process.env.PREVIEW_DIR + '/reports.png', fullPage: true })
  const download = page.waitForEvent('download')
  await studio.getByRole('button', { name: '导出 CSV' }).click()
  const exported = await download
  expect(exported.suggestedFilename()).toBe('report-' + jobId + '.csv')
  const csv = await readFile(await exported.path(), 'utf8')
  expect(csv).toContain('"华东","36"')
  expect(csv).toContain('"华北","30"')
  await exported.delete()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await studio.getByRole('button', { name: '保存更改' }).click()
  await expect(studio.getByRole('status')).toContainText('版本 2')
  await studio.getByRole('button', { name: '归档', exact: true }).click()
  await studio.getByRole('button', { name: '确认继续' }).click()
  await expect(studio.getByRole('status')).toContainText('已归档')
  const directory = await (await page.request.get(root, { headers })).json()
  expect(directory.reports.some((r: { id: number }) => r.id === id)).toBe(false)
})
