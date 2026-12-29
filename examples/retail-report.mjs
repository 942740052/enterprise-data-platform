import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'

// Keep credentials inside the Compose network and never follow redirects with them.
const secret = await readFile('/run/report/client-secret', 'utf8')
const response = await fetch('http://keycloak:8080/auth/realms/platform/protocol/openid-connect/token', {
  method: 'POST',
  redirect: 'error',
  signal: AbortSignal.timeout(15000),
  body: new URLSearchParams({
    grant_type: 'client_credentials',
    client_id: 'local-retail-report',
    client_secret: secret,
  }),
})
if (!response.ok) throw new Error(`Token endpoint returned HTTP ${response.status}`)
const { access_token: token } = await response.json()
if (!token) throw new Error('Missing access token')

async function api(path, body, expected = 200) {
  const result = await fetch('http://frontend/api/v1/' + path, {
    method: body ? 'POST' : 'GET',
    headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    redirect: 'error',
    signal: AbortSignal.timeout(15000),
  })
  assert.equal(result.status, expected, `${path} returned HTTP ${result.status}, expected ${expected}`)
  if (result.ok) return result.json()
}

const query = {
  workspaceId: 'retail',
  datasetId: 'trade_day',
  metrics: ['paid_amount@1', 'refund_amount@1'],
  dateRange: { from: '2026-11-01', to: '2026-11-02' },
  groupBy: ['biz_date'],
}
const report = await api('metrics/query', { ...query, filters: { store_id: ['A'] } })

if (process.argv.includes('--verify')) {
  const spaces = await api('workspaces')
  assert.deepEqual(spaces.map(s => [s.slug, s.canViewPipelineRuns, s.canManageReleases]),
    [['retail', false, false]])
  const datasets = await api('metric-datasets?workspaceId=retail')
  assert.deepEqual(datasets.map(d => [d.id, d.scopes]), [['trade_day', ['A']]])
  assert.deepEqual(await api('metric-datasets?workspaceId=techops'), [])
  assert.ok(report.releaseId && ['READY', 'STALE'].includes(report.coverage.status))
  assert.deepEqual(report.totals, { 'paid_amount@1': '170.00', 'refund_amount@1': '30.00' })
  assert.deepEqual(await api('metrics/query', query), report)
  await api('metrics/query', { ...query, filters: { store_id: ['A', 'B'] } }, 403)
  await api('metrics/query', {
    ...query, workspaceId: 'techops', datasetId: 'ticket_day', metrics: ['tickets_created@1'],
  }, 403)
  await api('pipeline-runs?workspaceId=retail', undefined, 403)
  await api('releases?workspaceId=retail', undefined, 403)
  await api('backfills?workspaceId=retail', undefined, 403)
  await api('assets?workspaceId=retail', undefined, 403)
  await api('overview', undefined, 403)
  await api('access?workspaceId=retail', undefined, 403)
  await api('sql/history?workspaceId=retail', undefined, 403)
  await api('sql/query', { workspaceId: 'retail', sql: 'SELECT * FROM trade_day' }, 403)
}

// Only run with the disposable 90-day fixture provisioned by tests/verify_query_load.py.
async function benchmark() {
  const cases = [7, 90].map(days => ({
    days, body: { ...query, dateRange: { from: days === 7 ? '2026-10-27' : '2026-08-05', to: '2026-11-02' } },
  }))
  async function check({ days, body }) {
    const result = await api('metrics/query', body)
    assert.equal(result.releaseId, report.releaseId)
    assert.equal(result.rows.length, days)
    assert.equal(result.coverage.missingDates.length, 0)
    assert.equal(result.totals['paid_amount@1'], (170 + days * 100).toFixed(2))
    assert.equal(result.totals['refund_amount@1'], '30.00')
  }
  for (const sample of cases) await check(sample)
  const times = { 7: [], 90: [] }
  let errors = 0
  const start = performance.now()
  await Promise.all(Array.from({ length: 50 }, async (_, index) => {
    for (let round = 0; round < 10; round++) {
      const sample = cases[(index + round) % 2]
      const before = performance.now()
      try {
        await check(sample)
      } catch {
        errors++
      } finally {
        times[sample.days].push(performance.now() - before)
      }
    }
  }))
  const p95 = values => Math.ceil(values.sort((a,b) => a-b)[Math.ceil(values.length * 0.95) - 1])
  const result = { concurrency: 50, requests: 500, errors, elapsedMs: Math.round(performance.now() - start),
    p95Ms: p95([...times[7], ...times[90]]), shortP95Ms: p95(times[7]), longP95Ms: p95(times[90]) }
  console.log(JSON.stringify(result))
  assert.ok(errors < 5 && result.p95Ms <= 2000, 'Sample load exceeds the pilot latency or error threshold')
}

// Test harness coordinates grant changes over stdin. The token stays inside this process.
if (process.argv.includes('--verify-revocation')) {
  const { createInterface } = await import('node:readline')
  const input = createInterface({ input: process.stdin })
  const commands = input[Symbol.asyncIterator]()
  assert.equal(report.totals['paid_amount@1'], '170.00')
  console.log('authorized')
  assert.equal((await commands.next()).value, 'revoked')
  await api('metrics/query', query, 403)
  assert.deepEqual(await api('metric-datasets?workspaceId=retail'), [])
  console.log('denied')
  assert.equal((await commands.next()).value, 'restored')
  assert.deepEqual(await api('metrics/query', query), report)
  input.close()
} else if (process.argv.includes('--benchmark')) await benchmark()
else console.log(JSON.stringify(report, null, 2))
