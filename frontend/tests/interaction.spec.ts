import { expect, test, type Page } from '@playwright/test'

async function owner(page: Page, target: string) {
  await page.goto('/?page=' + target)
  await page.getByRole('button', { name: '登录数据中台' }).click()
  await page.locator('[name=username]').fill('demo-owner')
  await page.locator('[name=password]').fill('LocalOwner!2026')
  await page.getByRole('button', { name: /^(sign in|登录|登錄)$/i }).click()
  await expect(page.getByRole('navigation', { name: '主导航' })).toBeVisible()
}

test('logout, back and reload cannot reopen the workspace', async ({ page }) => {
  await owner(page, 'access')
  await expect(page.getByLabel('账号列表')).toBeVisible()
  await page.getByRole('button', { name: '退出登录' }).click()
  const gate = page.getByRole('button', { name: '登录数据中台' })
  await expect(gate).toBeVisible({ timeout: 12000 })
  await page.goBack()
  await expect(page.getByLabel('账号列表')).toHaveCount(0)
  await page.goto('/?page=access')
  await expect(gate).toBeVisible()
  await page.reload()
  await expect(gate).toBeVisible()
})

test('file validation recovers when replacing a bad CSV and switching tabs', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 760 })
  await owner(page, 'sources&intake=1')
  await page.getByRole('button', { name: '导入 CSV / Excel' }).click()
  const send = page.getByRole('button', { name: '开始导入' })
  const input = page.getByLabel('选择 CSV 文件')
  const select = (csv: string) => input.setInputFiles({
    name: '销售数据.csv', mimeType: 'text/csv', buffer: Buffer.from(csv),
  })
  const error = page.getByRole('alert')
  await select('编号,编号\n001,002\n')
  await expect(error).toContainText('列名')
  await expect(send).toBeDisabled()
  await select('')
  await expect(error).toContainText('非空')
  await expect(send).toBeDisabled()
  await select('编号,说明,金额\n001,"待核对, 已入账",99.5\n002,已发货,82\n')
  const preview = page.getByLabel('文件预览')
  await expect(preview).toContainText('待核对, 已入账')
  await expect(error).toHaveCount(0)
  await expect(page.getByLabel('数据名称')).toHaveValue('销售数据')
  await page.getByRole('button', { name: 'PostgreSQL 连接' }).click()
  await expect(preview).toBeHidden()
  await page.getByRole('button', { name: '导入 CSV / Excel' }).click()
  await expect(preview).toContainText('001')
  expect(await input.evaluate((el: HTMLInputElement) => el.files?.[0]?.name)).toBe('销售数据.csv')
  await expect(send).toBeEnabled()
  await page.getByLabel('数据名称').fill('   ')
  await expect(send).toBeDisabled()
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(360)
})

test('metrics ranges, scope, trend, reset and empty asset search return to published data', async ({ page }) => {
  await owner(page, 'spaces&space=retail&view=metrics')
  const totals = page.getByLabel('区间合计')
  await expect(totals).toContainText('250.00')
  const chart = page.locator('.trend-chart')
  await expect(chart.locator('canvas')).toBeVisible()
  // Measure the resize event itself, before ECharts adjusts its canvas.
  await page.evaluate(() => {
    window.addEventListener('resize', () => {
      document.body.dataset.widthAtResize = String(document.documentElement.scrollWidth)
    }, { once: true })
  })
  await page.setViewportSize({ width: 320, height: 800 })
  await expect(page.locator('body')).toHaveAttribute('data-width-at-resize', '320')
  await expect.poll(() => chart.evaluate(el => el.clientWidth - el.querySelector('canvas')!.clientWidth)).toBe(0)
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.getByRole('button', { name: '查看退款额趋势' }).click()
  await expect(page.getByLabel('图表指标')).toHaveValue('refund_amount@1')
  await page.getByLabel('图表指标').selectOption('net_receipts@1')
  await expect(page.getByRole('button', { name: '查看净收款趋势' })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: '近 7 天' }).click()
  await expect(page.getByText('筛选已修改，查询后更新结果。')).toBeVisible()
  await page.getByRole('button', { name: '查询', exact: true }).click()
  await expect(page.getByText(/5 天尚无已发布数据/)).toBeVisible()
  await page.getByRole('button', { name: '重置' }).click()
  await expect(totals).toContainText('250.00')
  await page.getByRole('combobox', { name: '门店', exact: true }).selectOption('A')
  await page.getByRole('button', { name: '查询', exact: true }).click()
  await expect(totals).toContainText('170.00')
  await page.getByRole('button', { name: '资产目录', exact: true }).click()
  await page.getByLabel('搜索资产').fill('qa-no-such-asset')
  await page.getByRole('button', { name: '清空搜索' }).click()
  await expect(page.getByLabel('搜索资产')).toHaveValue('')
  await expect(page.getByLabel('指标血缘')).toBeVisible()
})

test('navigation, workspace panels and upload stay within the viewport', async ({ page }) => {
  test.setTimeout(95000)
  const failures: string[] = []
  page.on('pageerror', e => failures.push(e.message))
  page.on('response', res => {
    const path = new URL(res.url()).pathname
    if (path.startsWith('/api/v1/') && res.status() >= 400) failures.push(path + ' HTTP ' + res.status())
  })
  await owner(page, 'overview')
  async function verify(name: string) {
    await page.waitForLoadState('domcontentloaded')
    await page.evaluate(() => document.fonts.ready.then(() => undefined))
    for (const width of [320, 390, 768, 1280]) {
      await page.setViewportSize({ width, height: 850 })
      const overflow = await page.evaluate(async () => {
        await new Promise(requestAnimationFrame)
        return document.documentElement.scrollWidth - window.innerWidth
      })
      if (overflow > 1) failures.push(name + ' ' + width + 'px overflow by ' + overflow)
    }
  }
  for (const name of ['运行总览', '告警中心', '数据源管理', '任务编排', 'SQL 工作台', '用户权限', '报表设计', '共享报表', '工作空间']) {
    await page.getByRole('link', { name, exact: true }).click()
    await expect(page.getByRole('heading', { name, exact: true, level: 1 })).toBeVisible()
    await verify(name)
    if (name === '数据源管理') {
      await page.getByRole('button', { name: '接入快照', exact: true }).click()
      const list = page.getByRole('region', { name: '接入快照' })
      await list.getByLabel('搜索数据源').fill('qa-missing-source')
      await list.getByRole('button', { name: '清空搜索' }).click()
      await expect(list.getByLabel('搜索数据源')).toHaveValue('')
      await verify('接入快照')
      await page.getByRole('button', { name: '指标数据集', exact: true }).click()
      await expect(page.getByLabel('搜索数据源')).toBeVisible()
      await page.getByRole('button', { name: '数据源接入' }).click()
      await expect(page.getByLabel('连接名称')).toBeVisible()
      await verify('数据源接入')
    }
  }
  await page.getByRole('listitem').filter({ hasText: '零售经营' }).getByRole('button', { name: '查看指标' }).click()
  await expect(page.getByLabel('区间合计')).toBeVisible()
  for (const name of ['指标看板', '资产目录', '质量中心', '批次运维', '发布管理']) {
    const btn = page.getByRole('button', { name, exact: true })
    await btn.click()
    await expect(btn).toHaveAttribute('aria-pressed', 'true')
    await verify(name)
  }
  await page.getByRole('link', { name: '监控大屏' }).click()
  await expect(page.getByRole('button', { name: '返回运行总览' })).toBeVisible()
  await verify('监控大屏')
  expect(failures).toEqual([])
})
