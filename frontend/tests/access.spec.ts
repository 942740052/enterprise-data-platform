import { expect, test, type Page } from '@playwright/test'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createInterface } from 'node:readline'

async function login(page: Page, user: string, password: string) {
  await page.goto('/')
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.getByLabel(/username|用户名/i).fill(user)
  await page.locator('input[name="password"]').fill(password)
  const loaded = page.waitForResponse(res => res.url().endsWith('/api/v1/workspaces'))
  await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()
  return { authorization: (await loaded).request().headers().authorization }
}

test('access directory separates admins from operators', async ({ browser, page }) => {
  const endpoint = '/api/v1/access?workspaceId=retail'
  expect((await page.request.get(endpoint)).status()).toBe(401)
  const headers = await login(page, 'demo-owner', 'LocalOwner!2026')
  await page.getByRole('link', { name: '用户权限' }).click()
  await expect(page.getByRole('button', { name: /授予门店 B/ })).toBeVisible()
  if (process.env.PREVIEW_DIR) await page.screenshot({ path: process.env.PREVIEW_DIR + '/access.jpg', fullPage: true })
  await page.getByRole('button', { name: /授予门店 B/ }).click()
  await expect(page.getByRole('button', { name: '确认授予' })).toBeDisabled()
  await page.getByRole('button', { name: '取消' }).click()
  await page.getByLabel('管理工作空间').selectOption('techops')
  await expect(page.getByRole('article')).toContainText('ticket_day')
  await expect(page.getByLabel('账号列表')).not.toContainText('demo-retail')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  const directory = await (await page.request.get(endpoint, { headers })).json()
  const post = (targetId: number, permission: string, granted: boolean) => page.request.post(endpoint, {
    headers, data: { targetId, permission, granted, revision: directory.revision, reason: '权限校验' },
  })
  expect((await post(directory.actorId, 'ADMIN', false)).status()).toBe(403)
  expect((await post(directory.people.find((p: { serviceAccount: boolean }) => p.serviceAccount).id,
    'OPERATE', true)).status()).toBe(403)
  const reviewer = await browser.newPage({ baseURL: process.env.APP_URL ?? 'http://localhost:5173' })
  const other = await login(reviewer, 'demo-reviewer', 'LocalReview!2026')
  await expect(reviewer.getByRole('link', { name: '用户权限' })).toHaveCount(0)
  expect((await reviewer.request.get(endpoint, { headers: other })).status()).toBe(403)
  await reviewer.close()
})

test('a running report loses and regains store access with the same service token', async ({ page }) => {
  test.skip(process.env.COMPOSE_PROJECT_NAME !== 'platform-sql-acceptance' ||
    process.env.APP_URL !== 'http://localhost:5198', 'Disposable stack only')
  const headers = await login(page, 'demo-owner', 'LocalOwner!2026')
  const endpoint = '/api/v1/access?workspaceId=retail'
  const directory = async () => (await page.request.get(endpoint, { headers })).json()
  const initial = await directory()
  const targetId = initial.people.find((p: { name: string }) => p.name === 'local-retail-report').id
  const change = async (granted: boolean) => {
    const result = await page.request.post(endpoint, { headers, data: {
      targetId, permission: 'SCOPE', dataset: 'trade_day', scopeKey: 'A', granted,
      revision: (await directory()).revision, reason: '报表服务撤权演练',
    } })
    expect(result.status()).toBe(200)
  }
  const report = spawn('docker', ['compose', 'run', '--rm', '--no-deps', '-T',
    'retail-report', '--verify-revocation'], { cwd: '..', stdio: ['pipe', 'pipe', 'inherit'] })
  const finished = once(report, 'close')
  const output = createInterface({ input: report.stdout })[Symbol.asyncIterator]()
  try {
    expect((await output.next()).value).toBe('authorized')
    await change(false)
    try {
      report.stdin.write('revoked\n')
      expect((await output.next()).value).toBe('denied')
    } finally {
      await change(true)
    }
    report.stdin.end('restored\n')
    expect((await finished)[0]).toBe(0)
  } finally {
    report.stdin.end()
  }
})

test('scope change applies to an existing token and is reversible and audited', async ({ browser, page }) => {
  test.skip(process.env.TEST_RELEASE_CONTROL !== '1', 'Requires disposable stack')
  test.setTimeout(80000)
  const endpoint = '/api/v1/access?workspaceId=retail'
  const headers = await login(page, 'demo-owner', 'LocalOwner!2026')
  const shopper = await browser.newPage({ baseURL: process.env.APP_URL ?? 'http://localhost:5173' })
  const retail = await login(shopper, 'demo-retail', 'LocalRetail!2026')
  const read = async () => (await page.request.get(endpoint, { headers })).json()
  const initial = await read()
  const targetId = initial.people.find((p: { name: string }) => p.name === 'demo-retail').id
  const query = () => shopper.request.post('/api/v1/metrics/query', { headers: retail, data: {
    workspaceId: 'retail', datasetId: 'trade_day', metrics: ['paid_amount@1'], filters: { store_id: ['B'] },
    dateRange: { from: '2026-11-01', to: '2026-11-02' }, groupBy: ['biz_date'],
  } })
  const change = (permission: string, granted: boolean, revision: number, extra = {}) =>
    page.request.post(endpoint, { headers, data: { targetId, permission, granted, revision, reason: '测试', ...extra } })
  expect((await query()).status()).toBe(403)
  expect((await change('RELEASE', true, initial.revision)).status()).toBe(409)
  expect((await change('MEMBER', false, initial.revision)).status()).toBe(409)
  expect((await change('SCOPE', true, initial.revision, { dataset: 'ticket_day', scopeKey: 'X' })).status()).toBe(403)
  await page.getByRole('link', { name: '用户权限' }).click()
  const edit = async (action: string) => {
    await page.getByRole('button', { name: action + '门店 B · trade_day' }).click()
    await page.getByLabel('变更原因').fill('验收门店范围' + action)
    await page.getByRole('button', { name: '确认' + action }).click()
    await expect(page.getByLabel('授权记录')).toContainText('验收门店范围' + action)
  }
  try {
    await edit('授予')
    expect((await (await query()).json()).totals['paid_amount@1']).toBe('80.00')
    expect((await change('OPERATE', true, initial.revision)).status()).toBe(409)
    await edit('撤回')
    expect((await query()).status()).toBe(403)
    expect((await read()).revision).toBe(initial.revision + 2)
  } finally {
    const latest = await read()
    if (latest.grants.some((g: { principalId: number, scopeKey: string }) => g.principalId === targetId && g.scopeKey === 'B'))
      await change('SCOPE', false, latest.revision, { dataset: 'trade_day', scopeKey: 'B' })
    await shopper.close()
  }
})
