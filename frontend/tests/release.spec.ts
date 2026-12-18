import { execFileSync, spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { expect, test } from '@playwright/test'

const compose = (...args: string[]) => execFileSync('docker', ['compose', ...args], {
  cwd: '..', encoding: 'utf8', timeout: 45000,
})

// Run only against the disposable Compose stack. Deliberately stop and restart the dispatcher.
test('rolls back, reconciles an interrupted delivery and resumes guarded publication', async ({ page }) => {
  test.skip(process.env.TEST_RELEASE_CONTROL !== '1', 'Requires a local seeded stack and Docker control')
  test.setTimeout(150000)
  await page.goto('/')
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.getByLabel(/username|用户名/i).fill('demo-owner')
  await page.locator('input[name="password"]').fill('LocalOwner!2026')
  await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()
  const query = page.waitForRequest(req => req.url().endsWith('/api/v1/metrics/query'))
  await page.getByRole('listitem').filter({ hasText: '技术运营' }).getByRole('button').click()
  const authenticated = await query
  const headers = { authorization: authenticated.headers().authorization }
  const initial = await (await authenticated.response())!.json()
  expect(initial.totals['avg_resolution_minutes@1']).toBe('560.00')
  const get = (path: string) => page.request.get('/api/v1/' + path, { headers })
  const releases = async () => (await (await get('releases?workspaceId=techops')).json()).releases
  const target = (await releases()).find((row: { releaseId: number }) => row.releaseId !== initial.releaseId)
  expect(target).toBeTruthy()
  expect(target.resumeReleaseId).toBeNull()
  const first = await (await get('releases?workspaceId=techops&limit=1')).json()
  expect(first.releases).toHaveLength(1)
  expect(first.nextBefore).toBe(first.releases[0].batchId)
  const older = await (await get(`releases?workspaceId=techops&limit=1&before=${first.nextBefore}`)).json()
  expect(older.releases[0].batchId).toBeLessThan(first.nextBefore)
  expect((await get('releases?workspaceId=techops&limit=0')).status()).toBe(400)
  const url = '/api/v1/datasets/ticket_day/rollback'
  const data = {
    workspaceId: 'techops', expectedReleaseId: initial.releaseId, expectedRevision: target.revision,
    targetReleaseId: target.releaseId, reason: '演练历史工单版本切换',
  }
  const post = (body: typeof data, key: string) =>
    page.request.post(url, { data: body, headers: { ...headers, 'Idempotency-Key': key } })
  const other = (await (await get('releases?workspaceId=retail')).json()).releases[0]
  expect((await post({ ...data, targetReleaseId: other.releaseId }, randomUUID())).status()).toBe(404)
  expect((await post({ ...data, reason: ' ' }, randomUUID())).status()).toBe(400)
  expect((await post({ ...data, expectedRevision: target.revision + 1 }, randomUUID())).status()).toBe(409)
  await page.getByRole('button', { name: '发布管理' }).click()
  await page.getByRole('button', { name: '回滚到此版本' }).first().click()
  const submit = page.getByRole('button', { name: '提交操作' })
  await expect(submit).toBeDisabled()
  await page.getByLabel('操作原因').fill(data.reason)
  const history = page.getByLabel('操作记录')
  const stop = () => compose('stop', '-t', '2', 'release-worker')
  const start = () => compose('start', 'release-worker')
  stop()
  try {
    const accepted = page.waitForResponse(res => res.url().endsWith(url))
    await submit.click()
    const response = await accepted
    expect(response.status(), await response.text()).toBe(202)
    const operation = await response.json()
    const key = response.request().headers()['idempotency-key']
    expect(operation.status).toBe('PENDING')
    await expect(history).toContainText('等待执行')
    expect((await (await post(data, key)).json()).operationId).toBe(operation.operationId)
    expect((await post({ ...data, reason: 'different' }, key)).status()).toBe(409)
    expect((await get(`operations/${operation.operationId}?workspaceId=retail`)).status()).toBe(404)
    const crash = spawnSync('docker', ['compose', 'run', '--rm', '-T', '--no-deps',
      '--entrypoint', 'python', 'release-worker', '-'], {
      cwd: '..', encoding: 'utf8', timeout: 40000, input: `
import os
import release_worker as worker
original = worker.apply
def interrupt(*args):
    result = original(*args)
    assert result == (True, None), result
    os._exit(73)
worker.apply = interrupt
with worker.connect('platform') as platform, worker.connect('warehouse') as warehouse:
    worker.dispatch(platform, warehouse)
`,
    })
    expect(crash.status, crash.stderr).toBe(73)
    const lookup = async () => (await (await get(`operations/${operation.operationId}?workspaceId=techops`)).json())
    expect((await lookup()).status).toBe('PENDING')
    const pinned = (await releases())[0]
    expect(pinned.activeReleaseId).toBe(target.releaseId)
    expect(pinned.revision).toBe(target.revision + 1)
    start()
    await expect.poll(async () => (await lookup()).status, { timeout: 15000 }).toBe('SUCCEEDED')
    expect((await (await post(data, key)).json()).operationId).toBe(operation.operationId)
    expect((await releases())[0].revision).toBe(pinned.revision)
    expect(compose('exec', '-T', 'postgres', 'psql', '-XAt', '-U', 'local_admin', '-d', 'platform', '-c',
      `SELECT status FROM release_audit WHERE operation_id = '${operation.operationId}' ORDER BY occurred_at`))
      .toMatch(/^PENDING\r?\nSUCCEEDED\s*$/)
    const blocked = spawnSync('docker', ['compose', 'run', '--rm', '--no-deps', 'pipeline', 'run', 'techops'],
      { cwd: '..', encoding: 'utf8', timeout: 30000 })
    expect(blocked.status).toBe(1)
    expect(blocked.stderr).toContain('Resume publication')
    const latestBatch = async () => (await (await get('pipeline-runs?workspaceId=techops&limit=1')).json()).runs[0].batchId
    const beforeSchedule = await latestBatch()
    compose('run', '--rm', '-T', '--no-deps', '--entrypoint', 'python', 'pipeline', '-c',
      "from publish_snapshot import run, datetime, timezone; run('techops', datetime.now(timezone.utc))")
    expect(await latestBatch()).toBe(beforeSchedule)
    await page.getByRole('button', { name: '指标看板' }).click()
    await expect(page.getByText('历史版本', { exact: true })).toBeVisible()
    await expect(page.getByLabel('区间合计').locator('dd')).toHaveText(['4', '3', '80.00 分钟'])
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByRole('button', { name: '发布管理' }).click()
    await expect(page.getByText('已回滚 · 更新暂停')).toBeVisible()
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
    await page.getByRole('button', { name: '恢复发布', exact: true }).click()
    await page.getByLabel('操作原因').fill('结束演练，恢复工单数据更新')
    await submit.click()
    await expect(history.getByRole('listitem').first()).toContainText('恢复发布')
    await expect(history.getByRole('listitem').first()).toContainText('已完成', { timeout: 15000 })
    await expect(page.getByText('当前生效')).toBeVisible()
    const restored = (await releases())[0]
    expect(restored.activeReleaseId).toBe(initial.releaseId)
    expect(restored.resumeReleaseId).toBeNull()
    expect(restored.revision).toBe(target.revision + 2)
    expect((await post(data, randomUUID())).status()).toBe(409)
    await page.getByRole('button', { name: '指标看板' }).click()
    await expect(page.getByLabel('区间合计').locator('dd')).toHaveText(['4', '3', '560.00 分钟'])
  } finally {
    start()
    const state = (await releases())[0]
    if (state.resumeReleaseId === initial.releaseId) {
      await page.request.post('/api/v1/datasets/ticket_day/resume', {
        headers: { ...headers, 'Idempotency-Key': randomUUID() },
        data: { ...data, expectedReleaseId: state.activeReleaseId, expectedRevision: state.revision,
          targetReleaseId: initial.releaseId, reason: '恢复演练前版本' },
      })
    }
  }
})
