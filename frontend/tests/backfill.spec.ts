import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

const compose = (...args: string[]) => execFileSync('docker', ['compose', ...args], {
  cwd: '..', encoding: 'utf8', timeout: 60000,
})
const refund = (amount: number) => compose('exec', '-T', 'retail-source', 'psql', '-U', 'retail_seed',
  '-d', 'retail_source', '-v', 'ON_ERROR_STOP=1', '-c',
  `UPDATE trade.refunds SET amount_minor = ${amount} WHERE refund_id = 'R1'`)

async function login(page: Page, name: string, password: string) {
  await page.goto('/')
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.getByLabel(/username|用户名/i).fill(name)
  await page.locator('input[name="password"]').fill(password)
  await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()
  await page.getByRole('listitem').filter({ hasText: '零售经营' }).getByRole('button').click()
  await page.getByRole('button', { name: '发布管理' }).click()
  await expect(page.getByRole('button', { name: '申请补数' })).toBeEnabled()
}

test('backfill requires peer review and protects dates outside the approved range', async ({ page, browser }) => {
  test.skip(process.env.TEST_RELEASE_CONTROL !== '1', 'Disposable Compose stack only')
  test.setTimeout(160000)
  await login(page, 'demo-owner', 'LocalOwner!2026')
  const reviewer = await browser.newPage({ baseURL: process.env.APP_URL ?? 'http://localhost:5173' })
  const url = '/api/v1/datasets/trade_day/backfills'
  const requestRepair = async (day: string) => {
    await page.getByRole('button', { name: '申请补数' }).click()
    await page.getByLabel('开始日期').fill(day)
    await page.getByLabel('结束日期').fill(day)
    await page.getByLabel('操作原因').fill('核对退款 ' + randomUUID())
    const pending = page.waitForResponse(res => res.url().endsWith(url))
    await page.getByRole('button', { name: '提交操作' }).click()
    const response = await pending
    expect(response.status(), await response.text()).toBe(202)
    const job = await response.json()
    const { authorization, 'idempotency-key': key } = response.request().headers()
    const data = response.request().postDataJSON()
    const headers = { authorization, 'Idempotency-Key': key }
    expect((await (await page.request.post(url, { headers, data })).json()).id).toBe(job.id)
    expect((await page.request.post(url, { headers, data: { ...data, reason: 'changed' } })).status()).toBe(409)
    expect((await page.request.post(url, { headers: { ...headers, 'Idempotency-Key': randomUUID() },
      data: { ...data, dateFrom: '2026-10-31' } })).status()).toBe(409)
    expect((await page.request.post('/api/v1/backfills/' + job.id + '/approve?workspaceId=retail',
      { headers })).status()).toBe(409)
    return job
  }
  try {
    const first = await requestRepair('2026-11-01')
    await login(reviewer, 'demo-reviewer', 'LocalReview!2026')
    refund(2900)
    const record = (reason: string) => reviewer.getByLabel('补数记录').getByRole('listitem').filter({ hasText: reason })
    await record(first.reason).getByText('批准补数').click()
    await expect(record(first.reason)).toContainText('申请范围外', { timeout: 40000 })
    const second = await requestRepair('2026-11-02')
    await reviewer.getByRole('button', { name: '刷新', exact: true }).click()
    await record(second.reason).getByText('批准补数').click()
    await expect(record(second.reason)).toContainText('补数完成', { timeout: 40000 })
    const audit = compose('exec', '-T', 'postgres', 'psql', '-U', 'local_admin', '-d', 'platform', '-Atc',
      `SELECT string_agg(status, ',' ORDER BY occurred_at) FROM backfill_audit WHERE operation_id = '${second.id}'`)
    expect(audit.trim()).toBe('SUBMITTED,APPROVED,SUCCEEDED')
    const actual = compose('exec', '-T', 'postgres', 'psql', '-U', 'local_admin', '-d', 'warehouse', '-Atc',
      `SELECT amount_minor FROM metrics_pub.active_release JOIN metrics_pub.metric_event USING (release_id)
       WHERE workspace_slug = 'retail' AND metric_key = 'refund_amount@1'`)
    expect(actual.trim()).toBe('2900')
    await expect(page.getByLabel('补数记录').getByRole('listitem').filter({ hasText: second.reason }))
      .toContainText('补数完成', { timeout: 10000 })
    const rejected = await requestRepair('2026-11-01')
    await reviewer.getByRole('button', { name: '刷新', exact: true }).click()
    await record(rejected.reason).getByText('驳回').click()
    await expect(record(rejected.reason)).toContainText('已驳回')
    await expect(record(rejected.reason)).not.toContainText('批次 #')
  } finally {
    await reviewer.close()
    refund(3000)
    compose('run', '--rm', '--no-deps', 'pipeline', 'run', 'retail')
  }
})
