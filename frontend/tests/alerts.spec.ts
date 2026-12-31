import { execFileSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { expect, test, type Page } from '@playwright/test'

async function login(page: Page, user: string, password: string) {
  await page.goto('/')
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.getByLabel(/username|用户名/i).fill(user)
  await page.locator('input[name="password"]').fill(password)
  const loaded = page.waitForResponse(res => res.url().endsWith('/api/v1/workspaces'))
  await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()
  return { authorization: (await loaded).request().headers().authorization }
}

const root = '/api/v1/alerts'
const endpoint = root + '?workspaceId=retail'
test('alerts require operator privileges', async ({ page }) => {
  expect((await page.request.get(endpoint)).status()).toBe(401)
  const headers = await login(page, 'demo-retail', 'LocalRetail!2026')
  expect((await page.request.get(endpoint, { headers })).status()).toBe(403)
  expect((await page.request.post(root + '/1/acknowledge?workspaceId=retail',
    { headers, data: { note: 'test' } })).status()).toBe(403)
  await expect(page.getByRole('link', { name: '告警中心' })).toHaveCount(0)
})

test('isolated intake incidents retain acknowledgements until a successful retry', async ({ browser, page }) => {
  test.skip(process.env.COMPOSE_PROJECT_NAME !== 'platform-sql-acceptance' ||
    process.env.APP_URL !== 'http://localhost:5198', 'Disposable stack only')
  test.setTimeout(105000)
  const sql = (query: string) => execFileSync('docker', ['compose', 'exec', '-T', 'postgres', 'psql',
    '-XAtq', '-v', 'ON_ERROR_STOP=1', '-U', 'local_admin', '-d', 'platform', '-c', query],
    { cwd: '..', encoding: 'utf8', timeout: 12000 }).trim()
  await page.setViewportSize({ width: 1440, height: 1060 })
  const headers = await login(page, 'demo-owner', 'LocalOwner!2026')
  const reviewer = await browser.newPage({ baseURL: process.env.APP_URL })
  const name = 'alert-' + randomUUID()
  const label = name + ' / stock'
  const run = (status: 'FAILED' | 'SUCCEEDED') => Number(sql(`
    INSERT INTO intake_job(request_key,connection_id,actor,source_table,mapping,status,finished_at,error_code)
    SELECT gen_random_uuid(),id,actor,'stock',jsonb_build_object('sku','sku'),'${status}',clock_timestamp(),
           CASE WHEN '${status}'='FAILED' THEN 'CONNECTION_FAILED' END
    FROM intake_connection WHERE name='${name}' RETURNING id`))
  const find = async (auth = headers) => {
    const response = await page.request.get(endpoint, { headers: auth })
    expect(response.status()).toBe(200)
    return (await response.json()).incidents.find((i: { label: string }) => i.label === label)
  }
  try {
    const other = await login(reviewer, 'demo-reviewer', 'LocalReview!2026')
    expect((await page.request.get(endpoint + '&before=0', { headers })).status()).toBe(400)
    sql(`INSERT INTO intake_connection(name,profile,actor,profile_hash)
         SELECT '${name}','retail-inventory',actor,repeat('0',64) FROM intake_operators LIMIT 1`)
    const failed = run('FAILED')
    expect(failed).toBeGreaterThan(0)
    await expect.poll(async () => (await find())?.referenceId, { timeout: 28000 }).toBe(failed)
    const incident = await find()
    expect(incident.kind).toBe('INTAKE_FAILED')
    expect(await find(other)).toBeUndefined()
    const post = async (note: string, auth = headers, workspace = 'retail') => (await page.request.post(
      root + '/' + incident.id + '/acknowledge?workspaceId=' + workspace, { headers: auth, data: { note } })).status()
    expect(await post('test', other)).toBe(404)
    expect(await post('test', headers, 'techops')).toBe(404)
    expect(await post('  ')).toBe(400)
    await page.getByRole('link', { name: '告警中心' }).click()
    const center = page.getByRole('region', { name: '告警中心' })
    await center.getByLabel('告警工作空间').selectOption('retail')
    const row = center.getByRole('article', { name: label, exact: true })
    await expect(row).toContainText('接入同步失败')
    await row.getByRole('button', { name: '确认告警' }).click()
    const dialog = page.getByRole('dialog')
    const submit = dialog.getByRole('button', { name: '确认提交' })
    await expect(submit).toBeDisabled()
    const note = '正在核对同步任务与数据源状态'
    await dialog.getByLabel('处理说明').fill(note)
    await submit.click()
    await expect(center.getByRole('status')).toContainText('已确认告警 #' + incident.id)
    await expect(row).toContainText('已确认')
    expect(await post(note)).toBe(200)
    expect(await post('覆盖')).toBe(409)
    await row.locator('summary').click()
    await expect(row.getByText(note)).toBeVisible()
    if (process.env.PREVIEW_DIR) await page.screenshot({ path: process.env.PREVIEW_DIR + '/alerts.jpg', fullPage: true })
    await page.setViewportSize({ width: 390, height: 844 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
    const retry = run('FAILED')
    await expect.poll(async () => (await find())?.referenceId, { timeout: 28000 }).toBe(retry)
    expect(await find()).toMatchObject({ id: incident.id, note, resolvedAt: null })
    run('SUCCEEDED')
    await expect.poll(async () => (await find())?.resolvedAt, { timeout: 28000 }).toBeTruthy()
    await center.getByRole('button', { name: /已恢复/ }).click()
    await expect(row).toContainText('已恢复')
    await expect(row.getByRole('button', { name: '确认告警' })).toHaveCount(0)
  } finally {
    sql(`BEGIN;
         SELECT pg_advisory_xact_lock(hashtextextended('platform/alerts/INTAKE',0));
         DELETE FROM alert_delivery WHERE incident_id IN (
             SELECT id FROM alert_incident WHERE label='${label}' AND kind='INTAKE_FAILED');
         DELETE FROM alert_incident WHERE label='${label}' AND kind='INTAKE_FAILED';
         DELETE FROM intake_job WHERE connection_id IN (SELECT id FROM intake_connection WHERE name='${name}');
         DELETE FROM intake_connection WHERE name='${name}';
         COMMIT;`)
    await reviewer.close()
  }
})
