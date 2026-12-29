import { expect, test, type Page } from '@playwright/test'
import { spawn, execFileSync } from 'node:child_process'

async function login(page: Page, user: string, password: string) {
  await page.goto('/')
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.getByLabel(/username|用户名/i).fill(user)
  await page.locator('input[name="password"]').fill(password)
  const loaded = page.waitForResponse(res => res.url().endsWith('/api/v1/workspaces'))
  await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()
  return { authorization: (await loaded).request().headers().authorization }
}

const total = 'SELECT SUM("paid_amount@1") FROM trade_day'
const history = '/api/v1/sql/history?workspaceId=retail'
const query = '/api/v1/sql/query'
test('daily SQL respects workspace, store and personal history', async ({ page, browser }) => {
  await page.setViewportSize({width:1440,height:960})
  const headers = await login(page, 'demo-owner', 'LocalOwner!2026')
  await page.getByRole('link',{name:'SQL 工作台'}).click()
  const editor = page.getByLabel('SQL 编辑器')
  await expect(editor).toHaveValue(/trade_day/)
  await page.getByRole('button',{name:/运行查询/}).click()
  await expect(page.locator('tbody')).toContainText('230')
  if (process.env.PREVIEW_DIR) await page.screenshot({ path: process.env.PREVIEW_DIR + '/sql.jpg', fullPage:true })
  const unique = total + ' LIMIT ' + (1 + Date.now()%89) + ';'
  await editor.fill(unique)
  await editor.press('Control+Enter')
  await expect(page.locator('tbody')).toContainText('250')
  await page.getByRole('button',{name:/我的历史/}).click()
  await page.locator('.record').first().click()
  await expect(editor).toHaveValue(unique)
  await page.setViewportSize({width:390,height:844})
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await page.getByLabel('查询工作空间').selectOption('techops')
  await expect(editor).toHaveValue(/ticket_day/)
  await page.getByRole('button',{name:/运行查询/}).click()
  await expect(page.locator('tbody tr').first()).toBeVisible()
  const other = await browser.newPage()
  const retail = await login(other, 'demo-retail','LocalRetail!2026')
  const run = (sql:string,workspaceId='retail') => other.request.post(query,{headers:retail,data:{workspaceId,sql}})
  expect((await (await run(total)).json()).rows).toEqual([[170]])
  const mine = await (await other.request.get(history,{headers:retail})).json()
  expect(mine[0].sql).toBe(total)
  expect(mine.some((h:{sql:string})=>h.sql===unique)).toBe(false)
  expect((await (await page.request.get(history,{headers})).json())[0].sql).toBe(unique)
  expect((await run(total+" WHERE store_id = 'B'")).status()).toBe(403)
  expect((await run('SELECT * FROM ticket_day','techops')).status()).toBe(403)
  expect((await run('SELECT * FROM ticket_day')).status()).toBe(403)
  for(const sql of ['DELETE FROM trade_day',total+'; '+total,'SELECT "unknown@1" FROM trade_day',total+' LIMIT 91',total+" WHERE biz_date BETWEEN 'bad' AND 'bad'"])
    expect((await run(sql)).status(),sql).toBe(400)
  await other.close()
})

test('SQL admission limit and recovery after warehouse timeout', async ({page}) => {
  test.skip(process.env.COMPOSE_PROJECT_NAME !== 'platform-sql-acceptance' ||
    process.env.APP_URL !== 'http://localhost:5198', 'Disposable SQL environment only')
  const headers = await login(page,'demo-owner','LocalOwner!2026')
  const run = () => page.request.post(query,{headers,data:{workspaceId:'retail',sql:total}})
  expect((await run()).status()).toBe(200)
  const args = ['compose','exec','-T','postgres','psql','-U','local_admin','-d','warehouse','-Atc']
  const lock = spawn('docker',[...args,'BEGIN; LOCK TABLE metrics_pub.metric_event IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(9); COMMIT;'],{cwd:'..'})
  const done = new Promise(resolve=>lock.once('exit',resolve))
  const locks = (condition:string) => Number(execFileSync('docker',[...args,
    "SELECT count(*) FROM pg_locks WHERE relation='metrics_pub.metric_event'::regclass AND " + condition],{cwd:'..'}).toString())
  await expect.poll(()=>locks("granted AND mode='AccessExclusiveLock'")).toBe(1)
  const busy = Promise.all(Array.from({length:4},async ()=>(await run()).status()))
  await expect.poll(()=>locks('NOT granted')).toBe(4)
  expect((await run()).status()).toBe(429)
  expect(await busy).toEqual([504,504,504,504])
  await done
  expect((await run()).status()).toBe(200)
})
