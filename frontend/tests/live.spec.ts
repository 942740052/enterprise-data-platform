import { randomUUID } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'

const isolated = process.env.LIVE_ACCEPTANCE === '1' && process.env.APP_URL === 'https://localhost:9443'
test.skip(!isolated, 'Fresh standalone acceptance deployment only')
test.use({ ignoreHTTPSErrors: true, viewport: { width: 1440, height: 1000 } })

async function login(page: Page, username: string) {
  const file = '../.runtime/stage/' + username + '.initial'
  const temporary = readFileSync(file, 'utf8').trim()
  const next = 'A9v!' + randomUUID()
  await page.goto('/')
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.locator('input[name=username]').fill(username)
  await page.locator('input[name=password]').fill(temporary)
  await page.locator('input[type=submit], button[type=submit]').first().click()
  await page.locator('#password-new').fill(next)
  await page.locator('#password-confirm').fill(next)
  const loaded = page.waitForResponse(r => r.url().endsWith('/api/v1/workspaces'))
  await page.locator('input[type=submit], button[type=submit]').first().click()
  const response = await loaded
  expect(response.ok()).toBe(true)
  return { headers: { authorization: response.request().headers().authorization }, spaces: await response.json() }
}

test('standalone HTTPS, least privilege, workbook, CSV, report sharing and service client', async ({ page, browser }) => {
  test.skip(process.env.STAGE_TLS === '1')
  test.setTimeout(95000)
  expect((await page.request.get('/auth/admin/realms')).status()).toBe(404)
  expect((await page.request.get('/auth/realms/master/.well-known/openid-configuration')).status()).toBe(404)
  expect((await page.request.get('/api/v1/intake')).status()).toBe(401)
  const { headers, spaces } = await login(page, 'platform-owner')
  expect(spaces.map((s: { name: string }) => s.name)).toEqual(['企业数据'])
  await expect(page.getByRole('link', { name: '数据源管理' })).toBeVisible()
  await page.waitForLoadState('networkidle')
  if (process.env.PREVIEW_DIR) await page.screenshot({ path: process.env.PREVIEW_DIR + '/first-run.png' })
  const other = await browser.newPage({ baseURL: process.env.APP_URL, ignoreHTTPSErrors: true })
  const analyst = await login(other, 'analyst-test')
  expect(analyst.spaces).toEqual([])
  expect((await other.request.get('/api/v1/reports', { headers: analyst.headers })).status()).toBe(403)
  const access = '/api/v1/access?workspaceId=retail'
  const directory = await (await page.request.get(access, { headers })).json()
  const person = directory.people.find((p: { name: string }) => p.name === 'analyst-test')
  const grant = await page.request.post(access, { headers, data: {
    targetId: person.id, permission: 'MEMBER', granted: true, revision: directory.revision, reason: '新成员入职',
  } })
  expect(grant.ok(), await grant.text()).toBe(true)
  expect((await (await other.request.get('/api/v1/workspaces', { headers: analyst.headers })).json()).length).toBe(1)
  expect((await other.request.get('/api/v1/intake', { headers: analyst.headers })).status()).toBe(403)
  const token = await page.request.post('/auth/realms/platform/protocol/openid-connect/token', {
    form: { client_id: 'platform-reader', grant_type: 'client_credentials',
      client_secret: readFileSync('../.runtime/stage/reader.secret', 'ascii').trim() },
  })
  expect(token.status()).toBe(200)
  const service = { authorization: 'Bearer ' + (await token.json()).access_token }
  const asReader = async (path: string) => page.request.get('/api/v1/' + path, { headers: service })
  expect(await (await asReader('workspaces')).json()).toEqual([])
  const reader = directory.people.find((p: { serviceAccount: boolean }) => p.serviceAccount)
  const authorize = await page.request.post(access, { headers, data: {
    targetId: reader.id, permission: 'MEMBER', granted: true, revision: directory.revision + 1, reason: '验证只读集成',
  } })
  expect(authorize.status()).toBe(200)
  expect((await (await asReader('workspaces')).json()).length).toBe(1)
  expect((await asReader('intake')).status()).toBe(403)
  const root = '/api/v1/intake'
  const list = async () => (await page.request.get(root, { headers })).json()
  expect((await list()).profiles).toEqual([])
  await page.getByRole('link', { name: '数据源管理' }).click()
  await page.getByRole('button', { name: '数据源接入', exact: true }).click()
  await page.getByLabel('选择 CSV 文件').setInputFiles('../.runtime/stage/acceptance.xlsx')
  const selectSheet = page.getByRole('combobox', { name: '工作表', exact: true })
  await expect(selectSheet).toBeVisible({ timeout: 10000 })
  await expect(selectSheet).toHaveValue('空白页')
  await expect(page.getByRole('alert')).toContainText('工作表')
  await expect(page.getByRole('button', { name: '开始导入' })).toBeDisabled()
  await selectSheet.selectOption('部门')
  await expect(page.getByLabel('文件预览')).toContainText('物流部')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.getByRole('button', { name: '开始导入' }).click()
  await expect(page.getByText(/已导入 2 行/)).toBeVisible({ timeout: 18000 })
  const csv = '\uFEFF"编号",数量,日期\r\n001,4,2026-06-03\r\n001,7,2026-06-04\r\n002,20,2026-06-07\r\n'
  const file = { name: 'inventory.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) }
  await page.getByLabel('选择 CSV 文件').setInputFiles(file)
  await page.getByLabel('数据名称').fill('库存流水')
  await expect(page.getByLabel('文件预览')).toContainText('001')
  if (process.env.PREVIEW_DIR) await page.screenshot({ path: process.env.PREVIEW_DIR + '/preview.png', fullPage: true })
  const response = page.waitForResponse(r => r.url().endsWith(root + '/files'))
  await page.getByRole('button', { name: '开始导入' }).click()
  const receipt = await response
  expect(receipt.ok(), await receipt.text()).toBe(true)
  const jobId = (await receipt.json()).id
  await expect(page.getByText(/已导入 3 行/)).toBeVisible({ timeout: 20000 })
  if (process.env.PREVIEW_DIR) await page.screenshot({ path: process.env.PREVIEW_DIR + '/upload.png', fullPage: true })
  const result = await page.request.post('/api/v1/reports/preview', {
    headers, data: { jobId, chart: 'BAR', followLatest: false, dimension: 'column_1',
      metrics: [{ name: '合计', field: 'column_2', op: 'SUM' }] },
  })
  expect(result.ok(), await result.text()).toBe(true)
  expect((await result.json()).rows).toEqual(expect.arrayContaining([
    { dimension: '001', values: ['11'] }, { dimension: '002', values: ['20'] },
  ]))
  await page.getByRole('button', { name: '用此快照创建报表' }).click()
  await expect(page.getByLabel('主表快照')).toHaveValue(String(jobId))
  const name = '库存汇总 ' + randomUUID().slice(0, 6)
  await page.getByLabel('报表名称').fill(name)
  await page.getByRole('button', { name: '预览报表' }).click()
  await expect(page.getByRole('row').filter({ hasText: '001' })).toContainText('11')
  const created = page.waitForResponse(r => r.url().endsWith('/api/v1/reports') && r.request().method() === 'POST')
  await page.getByRole('button', { name: '保存报表' }).click()
  const report = await (await created).json()
  const path = '/api/v1/reports/' + report.id + '/shares'
  const view = 'shared-reports/' + report.id
  expect((await asReader(view)).status()).toBe(404)
  expect((await asReader('reports/' + report.id + '/shares')).status()).toBe(403)
  const share = (targetId: number, granted: boolean) => page.request.post(path, { headers, data: {
    targetId, granted, revision: report.revision, reason: '库存核对',
  } })
  expect((await share(reader.id, true)).status()).toBe(200)
  const summary = await (await asReader(view)).json()
  expect(summary.name).toBe(name)
  expect(summary).not.toHaveProperty('definition')
  expect(summary).not.toHaveProperty('source')
  expect(summary.rows).toContainEqual({ dimension: '001', values: ['11'] })
  await page.getByRole('button', { name: '管理共享' }).click()
  const dialog = page.getByRole('dialog', { name: '管理共享' })
  await dialog.getByLabel('接收成员').selectOption(String(person.id))
  await dialog.getByLabel('变更原因').fill('部门库存复核')
  await dialog.getByRole('button', { name: '确认共享' }).click()
  await expect(dialog.getByRole('status')).toContainText('已共享给')
  await dialog.getByRole('button', { name: '关闭' }).click()
  await other.goto('/?page=shared')
  await expect(other.getByRole('row').filter({ hasText: '002' })).toContainText('20')
  await other.setViewportSize({ width: 390, height: 900 })
  await expect.poll(() => other.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  expect((await share(person.id, false)).status()).toBe(200)
  expect((await other.request.get('/api/v1/' + view, { headers: analyst.headers })).status()).toBe(404)
  await other.close()
  const edited = await page.request.post('/api/v1/reports', { headers, data: {
    id: report.id, name: name + ' v2', revision: report.revision, definition: report.definition,
  } })
  expect(edited.status()).toBe(200)
  expect((await asReader(view)).status()).toBe(404)
  await page.getByRole('link', { name: '数据源管理' }).click()
  const snapshots = page.getByRole('region', { name: '接入快照' })
  await snapshots.getByLabel('搜索数据源').fill('库存流水')
  await expect(snapshots).toContainText('3 行')
  await snapshots.getByRole('button', { name: '创建报表' }).click()
  await expect(page.getByLabel('主表快照')).toHaveValue(String(jobId))
  await page.getByRole('link', { name: '任务编排' }).click()
  await page.getByRole('button', { name: '前往数据源接入' }).click()
  await expect(page.getByLabel('选择 CSV 文件')).toBeVisible()
  const key = randomUUID()
  const send = (content: string) => page.request.post(root + '/files', {
    headers, multipart: { file: { ...file, buffer: Buffer.from(content) }, name: '库存流水', requestKey: key },
  })
  expect((await send('A,A\n1,2\n')).status()).toBe(400)
  const id = (await (await send('A,B\n1,2,3\n')).json()).id
  expect((await (await send('A,B\n1,2,3\n')).json()).id).toBe(id)
  expect((await send(csv)).status()).toBe(409)
  await expect.poll(async () => (await list()).jobs.find((j: { id: number }) => j.id === id)?.errorCode,
    { timeout: 16000 }).toBe('CSV_INVALID')
})

test('standalone HTTPS connects to TLS PostgreSQL and rejects a mismatched server name', async ({ page }) => {
  test.skip(process.env.STAGE_TLS !== '1')
  const { headers } = await login(page, 'platform-owner')
  const root = '/api/v1/intake'
  const post = (path: string, data: object) => page.request.post(root + path, { headers, data })
  expect((await post('/test', { profile: 'wrong-host' })).status()).toBe(502)
  expect((await post('/test', { profile: 'external' })).status()).toBe(200)
  const src = await post('/connections', { profile: 'external', name: '库存库 ' + Date.now() })
  expect(src.status()).toBe(200)
  const job = await post('/jobs', {
    connectionId: (await src.json()).id, sourceTable: 'inventory', requestKey: randomUUID(),
    mapping: { code: 'code', quantity: 'qty' },
  })
  expect(job.status()).toBe(200)
  const { id } = await job.json()
  await expect.poll(async () => {
    const list = await (await page.request.get(root, { headers })).json()
    return list.jobs.find((j: { id: number }) => j.id === id)?.rowCount
  }, { timeout: 16000 }).toBe(2)

  // Leave a real fixed snapshot shared with the previously authorized client.
  // The independent consumer will reconcile the same id before and after recovery.
  const saved = await page.request.post('/api/v1/reports', { headers, data: {
    name: '库存系统对账', definition: {
      jobId: id, chart: 'TABLE', followLatest: false, dimension: 'code',
      metrics: [{ name: 'stock', field: 'qty', op: 'SUM' }],
    },
  } })
  expect(saved.status()).toBe(200)
  const report = await saved.json()
  expect(report.revision).toBe(1)
  const path = '/api/v1/reports/' + report.id + '/shares'
  const recipients = await (await page.request.get(path, { headers })).json()
  const reader = recipients.people.find((p: { serviceAccount: boolean, name: string }) =>
    p.serviceAccount && p.name === 'platform-reader')
  expect(reader.granted).toBe(false)
  const grant = await page.request.post(path, { headers, data: {
    revision: report.revision, targetId: reader.id, granted: true, reason: '源库和恢复实例对账',
  } })
  expect(grant.status()).toBe(200)
  writeFileSync('../.runtime/stage/inventory-report.id', String(report.id), { flag: 'wx' })
})
