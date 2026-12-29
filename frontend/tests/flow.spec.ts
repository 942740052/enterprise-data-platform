import { execFileSync, spawnSync } from 'node:child_process'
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

test('edit flow, drag and validate without saving',async ({page})=>{
  await page.setViewportSize({width:1440,height:960})
  await login(page,'demo-owner','LocalOwner!2026')
  await page.getByRole('link',{name:'任务编排'}).click()
  await page.getByRole('button',{name:'编辑编排'}).click()
  const editor=page.getByRole('region',{name:'编排编辑器'})
  await expect(editor).toContainText('依赖校验通过')
  if(process.env.PREVIEW_DIR) await page.screenshot({path:process.env.PREVIEW_DIR+'/editor.jpg',fullPage:true})
  const node=editor.getByRole('button',{name:/清洗与校验/})
  const box=(await node.boundingBox())!
  await page.mouse.move(box.x+20,box.y+20)
  await page.mouse.down()
  await page.mouse.move(box.x+38,box.y+60,{steps:4})
  await page.mouse.up()
  expect((await node.boundingBox())!.y).toBeGreaterThan(box.y+30)
  await editor.getByLabel('上游依赖').selectOption('2')
  await expect(editor).toContainText('循环依赖')
  await expect(editor.getByRole('button',{name:'应用调度'})).toBeDisabled()
  await editor.getByText('恢复默认布局与依赖').click()
  await expect(editor).toContainText('依赖校验通过')
  await page.setViewportSize({width:390,height:844})
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBe(390)
})

test('SQL task debug uses scoped batch records and stops monitoring during edits',async ({page})=>{
  await page.setViewportSize({width:1440,height:1150})
  const headers=await login(page,'demo-owner','LocalOwner!2026')
  await page.getByRole('link',{name:'任务编排'}).click()
  const monitor=page.getByLabel(/监控最新批次/)
  await monitor.check()
  await expect(page.getByText(/更新于/)).toBeVisible()
  const refresh=await page.waitForResponse(r=>r.url().includes('/api/v1/pipeline-runs?') && r.ok(),{timeout:15000})
  expect(new URL(refresh.url()).searchParams.get('datasetId')).toBe('trade_day')
  await page.getByText('编辑编排',{exact:true}).click()
  await page.getByRole('button',{name:/SQL 任务/}).click()
  await page.getByLabel('节点名称').fill('质量规则完整性')
  await page.getByRole('spinbutton',{name:'阈值'}).fill('4')
  await page.getByText('运行调试',{exact:true}).click()
  await expect(page.getByRole('status')).toContainText('返回 4 · 通过')
  if(process.env.PREVIEW_DIR) await page.screenshot({path:process.env.PREVIEW_DIR+'/sql-task.jpg',fullPage:true})
  const batchId=Number(await page.getByLabel('调试批次').inputValue())
  const check=(sql:string,datasetId='trade_day')=>page.request.post('/api/v1/flow/debug',{headers,
    data:{workspaceId:'retail',datasetId,batchId,sql}})
  expect((await check('SELECT COUNT(*) FROM quality_results; SELECT 1')).status()).toBe(400)
  expect((await check('DELETE FROM quality_results')).status()).toBe(400)
  expect((await check('SELECT COUNT(*) FROM quality_results','ticket_day')).status()).toBe(403)
  await page.getByLabel('查询示例').selectOption({index:2})
  await expect(page.getByRole('status')).toHaveCount(0)
  await page.getByText('运行调试',{exact:true}).click()
  await expect(page.getByRole('status')).toContainText('返回 0 · 未通过')
  await page.getByText('返回运行图').click()
  await expect(monitor).not.toBeChecked()
})

test('batch SQL checks execute after build and before publication',async ({page})=>{
  test.skip(process.env.COMPOSE_PROJECT_NAME!=='platform-sql-acceptance' ||
    process.env.APP_URL!=='http://localhost:5198','Disposable stack only')
  test.setTimeout(120000)
  const headers=await login(page,'demo-owner','LocalOwner!2026')
  const save=async(threshold:number,source=1,sql="SELECT COUNT(*) FROM quality_results WHERE outcome = 'PASS'")=>{
    const state=await (await page.request.get('/api/v1/flow?workspaceId=retail&datasetId=trade_day',{headers})).json()
    const plan=threshold<0?{gates:[],links:[]}:{gates:[{name:'质量完整性',kind:'SQL_MIN',threshold,x:50,y:90,sql}],
      links:[{source,target:3},{source:3,target:2}]}
    return page.request.post('/api/v1/flow',{headers,data:{workspaceId:'retail',datasetId:'trade_day',hours:1,
      apply:true,draft:[-1,0,1,4,68,50,24,96,68],revision:state.revision,plan}})
  }
  expect((await save(1,0)).status()).toBe(400)
  expect((await save(1,1,'SELECT * FROM trade_day')).status()).toBe(400)
  try {
    for(const threshold of [5,4]){
      expect((await save(threshold)).status()).toBe(200)
      const proc=spawnSync('docker',['compose','run','--rm','-T','--no-deps','pipeline','run','retail'],{cwd:'..',encoding:'utf8'})
      expect(proc.status,proc.stderr.slice(-500)).toBe(threshold===5?1:0)
      const {runs}=await (await page.request.get('/api/v1/pipeline-runs?workspaceId=retail&datasetId=trade_day&limit=1',{headers})).json()
      const events=await (await page.request.get('/api/v1/flow/events?workspaceId=retail&batchId='+runs[0].batchId,{headers})).json()
      expect(events.at(-1)).toMatchObject({kind:'SQL_MIN',actual:4,threshold,passed:threshold===4})
      expect(runs[0].status).toBe(threshold===4?'SUCCEEDED':'FAILED')
    }
  }finally{await save(-1)}
})

test('custom checks block and then allow publication',async ({page})=>{
  test.skip(process.env.COMPOSE_PROJECT_NAME!=='platform-sql-acceptance' ||
    process.env.APP_URL!=='http://localhost:5198','Disposable stack only')
  test.setTimeout(120000)
  await page.setViewportSize({width:1440,height:1050})
  const headers=await login(page,'demo-owner','LocalOwner!2026')
  const url='/api/v1/flow?workspaceId=retail&datasetId=trade_day'
  const current=async()=> (await page.request.get(url,{headers})).json()
  const base={workspaceId:'retail',datasetId:'trade_day',hours:1,apply:true,draft:[-1,0,1,4,68,50,24,96,68]}
  const clear=async()=>expect((await page.request.post('/api/v1/flow',{headers,data:{...base,revision:(await current()).revision,plan:{gates:[],links:[]}}})).status()).toBe(200)
  await clear()
  await page.getByRole('link',{name:'任务编排'}).click()
  await page.getByRole('button',{name:'编辑编排'}).click()
  await page.getByText(/添加校验节点/).click()
  await page.getByLabel('节点名称').fill('覆盖日期检查')
  await page.getByLabel('检查规则').selectOption('MIN_DAYS')
  await page.getByLabel('阈值').fill('999')
  await page.getByText('覆盖日期检查 → 版本发布 ×').click()
  await expect(page.getByText('应用调度',{exact:true})).toBeDisabled()
  await page.getByText('从选中节点连线').click()
  await page.locator('.board button').nth(1).click()
  await expect(page.getByText('应用调度',{exact:true})).toBeEnabled()
  for(const fails of [true,false]){
    if(!fails){
      await page.getByRole('button',{name:'编辑编排'}).click()
      await page.locator('.board button').nth(3).click()
      await page.getByLabel('阈值').fill('2')
      if(process.env.PREVIEW_DIR) await page.screenshot({path:process.env.PREVIEW_DIR+'/nodes.jpg',fullPage:true})
    }
    await page.getByText('应用调度',{exact:true}).click()
    await page.getByText('确认应用',{exact:true}).click()
    await expect(page.getByRole('status')).toContainText('调度配置已更新')
    const s=await current()
    const cycle={...s.plan,links:[...s.plan.links,{source:1,target:3}]}
    expect((await page.request.post('/api/v1/flow',{headers,data:{...base,revision:s.revision,plan:cycle}})).status()).toBe(400)
    const proc=spawnSync('docker',['compose','run','--rm','-T','--no-deps','pipeline','run','retail'],{cwd:'..',encoding:'utf8'})
    expect(proc.status,proc.stderr.slice(-500)).toBe(fails?1:0)
    await page.getByText('返回运行图').click()
    await page.getByText('刷新最新批次').click()
    const log=page.getByRole('region',{name:'执行日志'})
    await expect(log).toContainText('覆盖日期检查')
    await expect(log).toContainText(fails?'FLOW_GATE_FAILED':'发布版本')
    if(fails) await expect(page.getByRole('button',{name:/版本发布/})).toContainText('已阻塞')
    else if(process.env.PREVIEW_DIR) await page.screenshot({path:process.env.PREVIEW_DIR+'/events.jpg',fullPage:true})
  }
  await clear()
})

test('operator saves drafts and controls scheduled execution',async ({page,browser})=>{
  test.skip(process.env.COMPOSE_PROJECT_NAME!=='platform-sql-acceptance' ||
    process.env.APP_URL!=='http://localhost:5198','Disposable stack only')
  const headers=await login(page,'demo-owner','LocalOwner!2026')
  const url='/api/v1/flow?workspaceId=retail&datasetId=trade_day'
  const read=async()=> (await page.request.get(url,{headers})).json()
  const before=await read()
  const other=await browser.newPage()
  const retail=await login(other,'demo-retail','LocalRetail!2026')
  expect((await other.request.get(url,{headers:retail})).status()).toBe(403)
  await other.close()
  const submit=(revision:number,apply:boolean)=>page.request.post('/api/v1/flow',{headers,data:{
    workspaceId:'retail',datasetId:'trade_day',revision,hours:0,apply,draft:[-1,2,1,4,68,50,24,96,68]}})
  expect((await submit(before.revision,true)).status()).toBe(400)
  await page.getByRole('link',{name:'任务编排'}).click()
  await page.getByRole('button',{name:'编辑编排'}).click()
  await page.getByLabel('自动调度').selectOption('0')
  await page.getByLabel('上游依赖').selectOption('2')
  await page.getByText('保存草稿',{exact:true}).click()
  await expect(page.getByRole('status')).toContainText('草稿已保存')
  expect((await submit(before.revision,false)).status()).toBe(409)
  expect((await read()).activeHours).toBe(before.activeHours)
  await page.getByText('恢复默认布局与依赖').click()
  await page.getByText('重新加载',{exact:true}).click()
  await expect(page.getByRole('region',{name:'编排编辑器'})).toContainText('循环依赖')
  await page.getByText('恢复默认布局与依赖').click()
  for(const h of [0,6,1]){
    await page.getByLabel('自动调度').selectOption(String(h))
    await page.getByText('应用调度',{exact:true}).click()
    await page.getByText('确认应用',{exact:true}).click()
    await expect(page.getByRole('status')).toContainText('调度配置已更新')
    expect((await read()).activeHours).toBe(h)
    const code=`from publish_snapshot import *
if ${h} == 0:
    with connect_warehouse() as db:
        def count():
            return db.execute("SELECT count(*) FROM metrics_pub.pipeline_run WHERE workspace_slug='retail'").fetchone()[0]
        before = count()
        run("retail", datetime(2026,1,1,16,tzinfo=timezone.utc))
        assert count() == before
print([schedule_due(DATASETS["retail"], datetime(2026,1,1,h,tzinfo=timezone.utc)) for h in (16,17)])`
    const due=execFileSync('docker',['compose','run','--rm','-T','--no-deps','--entrypoint','python','pipeline','-'],{cwd:'..',input:code}).toString().trim()
    expect(due).toBe(h===0?'[False, False]':h===6?'[True, False]':'[True, True]')
  }
})
