<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import { batchSeconds, type Batch, type Overview } from './operations'
import ConsoleIcon from './ConsoleIcon.vue'
import MonitorScreen from './MonitorScreen.vue'
const props = defineProps<{
  screen?: boolean
  initialScope?: string
  canIntake?: boolean
  spaces: { slug: string, name: string, canManageReleases: boolean }[]
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
const emit = defineEmits<{
  close: []
  scope: [scope: string]
  open: [target: { page: 'sources' | 'reports' | 'alerts', intake?: boolean, job?: number }]
  inspect: [slug: string, panel: 'runs' | 'quality' | 'assets' | 'releases', batch?: number, dataset?: string]
}>()
const scope = ref(props.initialScope ?? '')
const chartType = ref<'line' | 'bar'>('line')
const data = ref<Overview>()
interface Snapshot {
  id: number
  connectionId: number
  sourceTable: string
  rowCount: number | null
  status: 'QUEUED' | 'FAILED' | 'SUCCEEDED'
  createdAt: string
}
interface Intake {
  connections: { id: number, name: string, profile: string }[]
  jobs: Snapshot[]
}
const intake = ref<Intake>()
const jobs = computed(() => (intake.value?.jobs ?? []).slice(0, 4).map(job => {
  const source = intake.value?.connections.find(c => c.id === job.connectionId)
  const title = source?.profile === 'csv-upload'
    ? source.name.replace(/ · [a-f0-9]{8}$/, '')
    : [source?.name, job.sourceTable].filter(Boolean).join(' / ')
  return { ...job, title }
}))
const canStart = computed(() => props.canIntake && (!scope.value || scope.value === 'retail'))
const jobStatus = { QUEUED: '等待或执行中', FAILED: '接入失败', SUCCEEDED: '接入成功' }
const rowCount = new Intl.NumberFormat('zh-CN')
const loading = ref(false)
const failed = ref(false)
const hover = ref<number>()
const names = { SUCCEEDED: '成功', FAILED: '失败', RUNNING: '运行中', INTERRUPTED: '中断' }
const phases: Record<string, string> = { extract: '接入', build: '建模与校验', publish: '发布' }
const spaces = computed(() => new Map(props.spaces.map(s => [s.slug, s])))
const date = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
const stamp = (value: string) => date.format(new Date(value))
const states = computed(() => data.value?.sources.flatMap(s => s.state ? [s.state] : []) ?? [])
const metrics = computed(() => states.value.reduce((sum, s) => sum + s.metricCount, 0))
const checks = computed(() => states.value.reduce((sum, s) => sum + s.checks, 0))
const passed = computed(() => states.value.reduce((sum, s) => sum + s.passed, 0))
const batches = computed(() => data.value?.batches.slice().reverse() ?? [])
const succeeded = computed(() => batches.value.filter(b => b.status === 'SUCCEEDED').length)
const running = computed(() => batches.value.filter(b => b.status === 'RUNNING').length)
const selected = computed(() => batches.value.find(b => b.batchId === hover.value) ?? batches.value.at(-1))
const duration = (b:Batch)=>batchSeconds(b,data.value!.asOf) ?? 0
const durationText = (b:Batch)=>batchSeconds(b,data.value!.asOf)===null?'时间异常':duration(b).toFixed(1)+' 秒'
const peak = computed(() => Math.ceil(Math.max(1, ...batches.value.map(duration)) / 2) * 2)
const chart = computed(() => batches.value.map((batch, index, series) => ({
  x: (index + .5) / series.length * 600,
  y: 160 - duration(batch) / peak.value * 160,
})))
const line = computed(() => chart.value.map(point => point.x + ',' + point.y).join(' '))
const area = computed(() => chart.value.length ?
  chart.value[0].x + ',160 ' + line.value + ' ' + chart.value.at(-1)!.x + ',160' : '')
const alerts = computed(() => (data.value?.sources ?? []).flatMap(({ dataset, state }) => {
  const issues: { title: string, detail: string, severity: number, action: () => void }[] = []
  const slug = dataset.workspaceId
  const run = () => emit('inspect', slug, 'runs', state?.batchId)
  const add = (title: string, detail: string, severity: number, action = run) =>
    issues.push({ title, detail: dataset.name + ' · ' + detail, severity, action })
  if (!state) add('尚未运行', '查看接入批次', 2)
  else {
    if (state.status === 'FAILED' || state.status === 'INTERRUPTED') {
      add(phases[state.phase] + names[state.status], '批次 #' + state.batchId, 0)
    } else if (state.staleReason === 'REFRESH_FAILED') {
      add('上次刷新失败', '查看运行记录', 0, () => emit('inspect', slug, 'runs'))
    }
    if (state.checks > state.passed)
      add('质量检查异常', (state.checks - state.passed) + ' 项未通过', 0, () => emit('inspect', slug, 'quality', state.batchId))
    if (state.staleReason === 'RELEASE_PINNED')
      add('已回滚，更新暂停', '版本 #' + state.releaseId, 1, () => emit('inspect', slug,
        spaces.value.get(slug)?.canManageReleases ? 'releases' : 'runs'))
    if (state.staleReason === 'SOURCE_LAG' && state.dataAsOf)
      add('源数据已过期', stamp(state.dataAsOf), 1)
    if (!state.releaseId) add('尚未发布', '查看批次 #' + state.batchId, 2)
    else if (!state.metricCount) add('缺少血缘记录', '版本 #' + state.releaseId, 2)
  }
  return issues
}).sort((a,b) => a.severity - b.severity))

let timer: number | undefined
let controller: AbortController | undefined
async function load() {
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  failed.value = false
  try {
    const query = scope.value ? '?workspaceId=' + encodeURIComponent(scope.value) : ''
    const result = await props.request<Overview>('/api/v1/overview' + query, { signal: current.signal })
    if (current.signal.aborted) return
    // Standalone installations can have real file imports before domain pipelines are configured.
    const recent = !props.screen && canStart.value && !result.sources.length && !result.batches.length
      ? await props.request<Intake>('/api/v1/intake', { signal: current.signal }).catch(() => undefined)
      : undefined
    if (!current.signal.aborted) {
      intake.value = recent
      data.value = result
    }
  } catch {
    if (!current.signal.aborted) {
      data.value = undefined
      failed.value = true
    }
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}
watch(() => props.initialScope, value => {
  if (scope.value !== (value ?? '')) {
    scope.value = value ?? ''
    resetScope()
  }
})
function changeScope() {
  emit('scope', scope.value)
  resetScope()
}
function resetScope() {
  data.value = undefined
  hover.value = undefined
  load()
}
function refreshVisible() {
  if (!document.hidden && !loading.value) load()
}
onMounted(() => {
  load()
  timer = window.setInterval(refreshVisible, props.screen ? 10000 : 30000)
  document.addEventListener('visibilitychange', refreshVisible)
})
onUnmounted(() => {
  controller?.abort()
  window.clearInterval(timer)
  document.removeEventListener('visibilitychange', refreshVisible)
})
</script>

<template>
  <MonitorScreen v-if="screen" :spaces="props.spaces" :data="data" :alerts="alerts" :loading="loading" :failed="failed"
    :scope="scope" @filter="scope=$event;changeScope()" @refresh="load" @close="emit('close')"
    @inspect="(slug,panel,batch,dataset)=>emit('inspect',slug,panel,batch,dataset)" />
  <section v-else class="overview" aria-label="运行总览">
    <header>
      <div>
        <h1>运行总览</h1>
        <small v-if="data"><span class="pulse"></span>更新于 {{ stamp(data.asOf) }} · 每 30 秒刷新</small>
      </div>
      <div class="controls">
        <select v-model="scope" aria-label="总览工作空间" @change="changeScope">
          <option value="">全部运维空间</option>
          <option v-for="s in props.spaces" :key="s.slug" :value="s.slug">{{ s.name }}</option>
        </select>
        <button class="secondary" :disabled="loading" @click="load"><ConsoleIcon name="refresh" :class="{ spinning: loading }" />刷新</button>
      </div>
    </header>

    <p v-if="failed" class="notice" role="alert">暂时无法读取总览，请刷新重试或从下方进入工作空间。</p>
    <div v-else-if="!data" class="panel pending" role="status">正在汇总运行信息…</div>
    <section v-else-if="!data.sources.length && !batches.length && jobs.length" class="panel recent" aria-label="最近接入">
      <div class="heading">
        <h2>最近接入</h2>
        <small>北京时间</small>
        <button class="goto" @click="emit('open', { page: 'sources', intake: true })">数据源接入<ConsoleIcon name="next" /></button>
      </div>
      <article v-for="job in jobs" :key="job.id">
        <div class="dataset">
          <span><ConsoleIcon name="sources" /></span>
          <div><strong>{{ job.title }}</strong><small>#{{ job.id }} · {{ stamp(job.createdAt) }}</small></div>
        </div>
        <div :data-status="job.status">{{ jobStatus[job.status] }}</div>
        <span>{{ job.rowCount === null ? '—' : rowCount.format(job.rowCount) + ' 行' }}</span>
        <button v-if="job.status === 'SUCCEEDED'" @click="emit('open', { page: 'reports', job: job.id })">设计报表</button>
        <button v-else @click="emit('open', { page: 'sources', intake: true })">查看任务</button>
      </article>
    </section>
    <section v-else-if="!data.sources.length && !batches.length" class="panel start">
      <div>
        <span class="stat-icon"><ConsoleIcon name="sources" /></span>
        <h2>{{ canStart ? '接入业务数据，创建第一张报表' : '当前范围还没有运行数据' }}</h2>
        <template v-if="canStart">
          <p v-if="intake">上传 CSV 或 Excel 表格，也可以连接已配置的 PostgreSQL 数据库。接入完成后，选择要分析的字段并生成图表。</p>
          <p v-else role="alert">暂时无法读取接入记录，请刷新重试，或进入数据源接入检查状态。</p>
          <div class="controls">
            <button class="primary" @click="emit('open', {page:'sources', intake:true})">数据源接入<ConsoleIcon name="arrow" /></button>
            <button class="secondary" @click="emit('open', {page:'reports'})">报表设计</button>
          </div>
        </template>
        <p v-else>数据集接入并完成首次运行后，这里将展示批次耗时、质量检查和发布状态。</p>
      </div>
      <div aria-hidden="true" class="steps">
        <ConsoleIcon name="sources" /><ConsoleIcon name="arrow" /><ConsoleIcon name="flow" />
        <ConsoleIcon name="arrow" /><ConsoleIcon name="reports" />
      </div>
    </section>

    <template v-else>
      <div class="stats">
        <div class="panel">
          <span class="stat-icon"><ConsoleIcon name="reports" /></span>已发布指标
          <strong>{{ metrics }}</strong><small>{{ data.sources.length }} 个登记数据集</small>
        </div>
        <div class="panel">
          <span class="stat-icon"><ConsoleIcon name="ok" /></span>近期成功批次
          <strong>{{ succeeded }} <i>/ {{ batches.length }}</i></strong>
          <small>失败或中断 {{ batches.length - succeeded - running }} · 运行中 {{ running }}</small>
        </div>
        <div class="panel">
          <span class="stat-icon"><ConsoleIcon name="access" /></span>质量检查通过
          <strong>{{ checks ? passed : '—' }} <i v-if="checks">/ {{ checks }}</i></strong>
          <small>各数据集最新批次</small>
        </div>
        <div class="panel" :class="{ warning: alerts.length }">
          <span class="stat-icon"><ConsoleIcon name="alerts" /></span>当前告警
          <strong>{{ alerts.length }}</strong><small>{{ alerts.filter(a => !a.severity).length }} 项运行或质量异常</small>
        </div>
      </div>

      <div class="middle">
        <section class="panel chart" aria-label="批次耗时">
          <div class="heading">
            <h2>批次耗时</h2>
            <small>最近 {{ batches.length }} 次 · 秒</small>
            <div v-if="selected" class="modes" role="group" aria-label="选择图表">
              <button aria-label="折线图" title="折线图" :aria-pressed="chartType === 'line'" @click="chartType='line'"><ConsoleIcon name="trend" /></button>
              <button aria-label="柱状图" title="柱状图" :aria-pressed="chartType === 'bar'" @click="chartType='bar'"><ConsoleIcon name="reports" /></button>
            </div>
          </div>
          <template v-if="selected">
            <div class="plot">
              <div class="axis" aria-hidden="true">
                <span v-for="step in [4,3,2,1,0]" :key="step">{{ peak * step / 4 }}</span>
              </div>
              <div class="graph" :class="chartType" @mouseleave="hover = undefined">
                <svg viewBox="0 0 600 160" preserveAspectRatio="none" aria-hidden="true">
                  <defs>
                    <linearGradient id="duration-fill" x2="0" y2="1">
                      <stop stop-color="#4589ff" stop-opacity=".22" /><stop offset="1" stop-color="#448fff" stop-opacity=".025" />
                    </linearGradient>
                  </defs>
                  <line v-for="y in [0,40,80,120,160]" :key="y" x1="0" x2="600" :y1="y" :y2="y" stroke="#dde6f3" stroke-dasharray="4 4" />
                  <g v-if="chartType === 'line'">
                    <polygon :points="area" fill="url(#duration-fill)" />
                    <polyline :points="line" fill="none" stroke="#3477ef" stroke-linejoin="round" stroke-width="2.5" vector-effect="non-scaling-stroke" />
                  </g>
                </svg>
                <button v-for="b in batches" :key="b.batchId" :data-status="b.status"
                  :class="{ active: selected.batchId === b.batchId }"
                  :aria-label="'批次 #' + b.batchId + ' ' + names[b.status] + ' ' + durationText(b)"
                  @mouseenter="hover = b.batchId" @focus="hover = b.batchId" @blur="hover = undefined"
                  @click="emit('inspect', b.workspaceId, 'runs', b.batchId)">
                  <span :style="{ '--value': duration(b) / peak * 100 + '%' }"></span>
                </button>
              </div>
            </div>
            <div class="legend"><span>较早</span><b>成功</b><b>失败或中断</b><b>运行中</b><span>最新</span></div>
            <button class="detail" @click="emit('inspect', selected.workspaceId, 'runs', selected.batchId)">
              <strong>#{{ selected.batchId }} · {{ spaces.get(selected.workspaceId)?.name }}</strong>
              <span>{{ stamp(selected.startedAt) }}</span>
              <strong>{{ names[selected.status] }} · {{ durationText(selected) }} <ConsoleIcon name="arrow" /></strong>
            </button>
          </template>
          <p v-else class="empty">尚无运行记录</p>
        </section>
        <section class="panel alerts" aria-label="当前告警">
          <div class="heading">
            <h2>当前告警</h2><small>{{ alerts.length }} 项</small>
            <button class="goto" @click="emit('open', {page:'alerts'})">告警中心<ConsoleIcon name="next" /></button>
          </div>
          <div class="issues">
            <button v-for="(item, index) in alerts" :key="index + item.detail + item.title" :data-severity="item.severity" @click="item.action()">
              <span class="flag"><ConsoleIcon name="warning" /></span>
              <div><strong>{{ item.title }}</strong><small>{{ item.detail }}</small></div>
              <ConsoleIcon name="next" />
            </button>
            <p v-if="!alerts.length" class="empty"><ConsoleIcon name="ok" />{{ data.sources.length ? '当前没有待处理告警' : '尚无登记数据集' }}</p>
          </div>
        </section>
      </div>
      <section class="panel sources" aria-label="数据源与发布">
        <div class="heading">
          <h2>数据源与发布</h2><small>北京时间</small>
          <button class="goto" @click="emit('open', {page:'sources'})">管理数据源<ConsoleIcon name="next" /></button>
        </div>
        <p v-if="!data.sources.length" class="empty">当前范围还没有登记数据集。</p>
        <div v-for="{ dataset: d, state: s } in data.sources" :key="d.workspaceId + '/' + d.datasetId" class="source">
          <div class="dataset">
            <span><ConsoleIcon name="sources" /></span>
            <div><strong>{{ d.name }}</strong><small>{{ s?.connector ?? '来源待确认' }} · {{ d.datasetId }}</small></div>
          </div>
          <div><small>最新批次</small><button v-if="s" :data-status="s.status" @click="emit('inspect', d.workspaceId, 'runs', s.batchId)">#{{ s.batchId }} · {{ names[s.status] }}</button><span v-else>尚未运行</span></div>
          <div><small>数据截至</small>{{ s?.dataAsOf ? stamp(s.dataAsOf) : '暂无发布' }}</div>
          <div><small>生效版本</small>{{ s?.releaseId ? '#' + s.releaseId : '—' }}</div>
          <div class="links">
            <button v-if="s?.metricCount" @click="emit('inspect', d.workspaceId, 'assets', undefined, d.datasetId)">{{ s.metricCount }} 项指标</button>
            <button v-if="s?.checks" @click="emit('inspect', d.workspaceId, 'quality', s.batchId)">质量报告</button>
            <button v-if="spaces.get(d.workspaceId)?.canManageReleases" @click="emit('inspect', d.workspaceId, 'releases')">发布管理</button>
          </div>
        </div>
      </section>
    </template>
    <h2 class="spaces">工作空间</h2>
  </section>
</template>

<style scoped>
.overview { display: grid; gap: 16px; margin-bottom: 14px; font-size: 14px; container-type: inline-size; font-variant-numeric: tabular-nums; }
header, .heading, .controls, .controls button, .detail, .legend, .links, .issues button, .dataset, .steps, .goto { display: flex; align-items: center; gap: 10px; }
header { justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 4px; }
header small { margin-top: 4px; }
.pulse { display: inline-block; width: 6px; height: 6px; background: #0b9c7a; border-radius: 50%; box-shadow: 0 0 0 3px #0b9c7a19; margin: 0 8px 1px 3px; }
select { padding: 7px 30px 7px 12px; background: #fff; color: inherit; border-radius: 7px; border: 1px solid #cfdbea; max-width: 240px; }
h2 { font-size: 17px; }
small { display: block; color: var(--muted); font-size: 12px; font-weight: 400; }
button:not(.secondary, .primary) { border: 0; background: transparent; color: var(--accent); padding: 0; }
.controls button { justify-content: center; gap: 7px; }
.controls svg { width: 16px; }
.spinning { animation: rotate .85s linear infinite; }
@keyframes rotate { to { transform: rotate(360deg); } }
.pending, .empty { display: grid; justify-items: center; align-content: center; gap: 12px; text-align: center; min-height: 212px; color: var(--muted); }
.empty svg { width: 34px; height: 34px; color: #159c79; }
.start { display: grid; grid-template-columns: 1.5fr 1fr; align-items: center; gap: 32px; background: linear-gradient(115deg,#fff 38%,#edf4ff); padding: clamp(22px, 4cqw, 50px); }
.start h2 { margin: 18px 0 10px; font-size: 21px; }
.start p { line-height: 1.95; color: var(--muted); max-width: 500px; }
.start .controls { margin-top: 24px; flex-wrap: wrap; }
.steps { justify-content: center; color: var(--accent); }
.steps svg:nth-child(odd) { width: 6cqw; height: 6cqw; padding: 1.6cqw; background: #fff; border-radius: 1.6cqw; box-shadow: 0 10px 30px #105cd71a; }
.steps svg:nth-child(3) { color: white; background: var(--accent); }
.steps svg:nth-child(even) { width: 2cqw; height: 2cqw; color: #8cb4f2; }
.recent .heading { padding: 16px 20px; }
.recent article {
  display: grid;
  grid-template-columns: minmax(0, 2fr) 1fr 1fr auto;
  gap: 8px 16px;
  align-items: center;
  padding: 16px 20px;
  overflow-wrap: anywhere;
  border-top: 1px solid #e9eef5;
}
.recent article:hover { background: #f9fbff; }
.recent article button { padding: 6px 0; }
.recent article button:hover { text-decoration: underline; }
.recent [data-status=SUCCEEDED] { color: #00775e; }
.recent [data-status=FAILED] { color: #b73335; }
.stats { display: grid; gap: 16px; grid-template-columns: repeat(4,minmax(0,1fr)); }
.stats .panel { padding: 18px 20px 16px; font-weight: 500; color: #43556e; }
.stat-icon { display: grid; place-items: center; width: 36px; height: 36px; border-radius: 10px; color: var(--accent); background: #eaf1ff; }
.stat-icon svg { width: 19px; height: 19px; }
.stats .stat-icon { float: right; }
.stats .panel:nth-child(2) .stat-icon { color: #007c68; background: #e2f7f1; }
.stats .panel:nth-child(3) .stat-icon { color: #6650d2; background: #f0edff; }
.stats .warning .stat-icon { color: #b46504; background: #fff3de; }
.stats strong { display: block; margin: 5px 0 8px; font-size: 31px; line-height: 1.22; color: var(--ink); }
.stats i { font-size: 17px; color: var(--muted); font-weight: 500; font-style: normal; }
.middle { display: grid; gap: 16px; grid-template-columns: minmax(0,1.8fr) minmax(315px,1fr); }
.heading { min-height: 32px; }
.chart, .alerts { padding: 16px 20px; }
.modes { margin-left: auto; background: #f3f6fb; display: flex; border-radius: 7px; padding: 3px; }
.modes button { width: 33px; height: 26px; border-radius: 5px; color: var(--muted); }
.modes button[aria-pressed="true"] { background: #fff; color: var(--accent); box-shadow: 0 1px 4px #18325726; }
.modes svg { width: 16px; }
.plot { display: flex; margin: 25px 4px 0 0; gap: 12px; }
.axis { display: flex; flex-direction: column; justify-content: space-between; margin: -9px 0; color: var(--muted); text-align: right; font-size: 12px; }
.graph { position: relative; flex: 1; display: flex; height: 156px; }
.graph svg { position: absolute; inset: 0; height: 100%; width: 100%; overflow: visible; }
.graph button { position: relative; flex: 1; --series: #3377ec; }
.graph button[data-status="FAILED"], .graph button[data-status="INTERRUPTED"] { --series: #de4c50; }
.graph button[data-status="RUNNING"] { --series: #12a38b; }
.graph button.active::before { content: ""; position: absolute; left: 50%; top: 0; bottom: 0; border-left: 1px dashed #9abdf5; }
.graph button span { display: block; position: absolute; left: 50%; background: var(--series); }
.graph.line button span { width: 8px; height: 8px; bottom: var(--value); transform: translate(-50%,50%); border-radius: 50%; border: 1.5px solid #fff; }
.graph.line .active span { box-shadow: 0 0 0 4px #2369d72b; width: 11px; height: 11px; }
.graph.bar button span { bottom: 0; width: min(60%, 42px); transform: translateX(-50%); border-radius: 3px 3px 0 0; height: max(3px, var(--value)); opacity: .8; }
.graph.bar .active span { opacity: 1; }
.legend { justify-content: center; color: var(--muted); font-size: 12px; margin: 13px 2px 14px; gap: 14px; }
.legend span:first-child { margin-right: auto; }
.legend span:last-child { margin-left: auto; }
.legend b { display: flex; gap: 6px; align-items: center; font-weight: 400; }
.legend b::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: #3377ec; }
.legend b:nth-of-type(2)::before { background: #de4c50; }
.legend b:nth-of-type(3)::before { background: #12a38b; }
.chart .detail { justify-content: space-between; flex-wrap: wrap; width: 100%; padding: 10px 12px; background: #f4f8ff; border-radius: 7px; color: var(--ink); gap: 6px; font-size: 13px; }
.detail span { color: var(--muted); }
.detail strong:last-child { color: var(--accent); }
.detail svg { width: 15px; margin-left: 3px; }
.chart .detail:hover, .issues button:hover { background: var(--accent-pale); }
.goto { margin-left: auto; gap: 2px; font-size: 13px; }
.goto:hover, .source button:hover { text-decoration: underline; }
.goto svg { width: 14px; }
.issues { margin-top: 8px; max-height: 261px; overflow-y: auto; scrollbar-width: thin; }
.issues button { width: 100%; gap: 12px; padding: 16px 0; text-align: left; color: var(--ink); overflow-wrap: anywhere; }
.issues button + button, .source { border-top: 1px solid #e9eef5; }
.issues small { margin-top: 4px; }
.issues button > svg { margin-left: auto; color: var(--muted); width: 15px; }
.flag, .dataset > span { flex: none; display: grid; place-items: center; width: 34px; height: 34px; background: #fff3de; color: #ab6207; border-radius: 9px; }
[data-severity="0"] .flag { background: #ffeded; color: #b73335; }
[data-severity="2"] .flag, .dataset > span { background: #edf4ff; color: var(--accent); }
.sources .heading { padding: 16px 20px; }
.source { display: grid; grid-template-columns: minmax(150px,1.6fr) 1fr 1fr .78fr auto; gap: 12px; align-items: center; padding: 16px 20px; overflow-wrap: anywhere; }
.source:hover { background: #f9fbff; }
.source small { margin-bottom: 4px; }
.dataset small { margin: 4px 0 0; }
.links { gap: 16px; font-size: 13px; }
.source [data-status="SUCCEEDED"] { color: #00775e; }
.source [data-status="FAILED"], .source [data-status="INTERRUPTED"] { color: #b73335; }
.spaces { margin-top: 9px; }
@container (max-width: 930px) {
  .stats { gap: 10px; }
  .stats .panel { padding: 15px; font-size: 13px; }
  .stats .stat-icon { width: 28px; height: 28px; border-radius: 8px; }
  .stat-icon svg { width: 16px; height: 16px; }
  .stats strong { font-size: 27px; }
  .source { grid-template-columns: 1.4fr 1fr 1fr .65fr; }
  .links { grid-column: 1 / -1; }
}
@container (max-width: 785px) {
  .stats { grid-template-columns: repeat(2, minmax(0,1fr)); }
  .middle, .start { grid-template-columns: minmax(0,1fr); }
  .steps { display: none; }
  .issues { max-height: 320px; }
  .empty { min-height: 100px; }
}
@container (max-width: 540px) {
  .recent article { grid-template-columns: auto 1fr auto; font-size: 13px; }
  .recent article, .recent .heading { padding: 14px; }
  .overview > header, .overview > header > .controls { width: 100%; }
  select { flex: 1; max-width: none; }
  .stats .panel { padding: 12px; }
  .stats strong { font-size: 25px; }
  .stats i { font-size: 15px; }
  .chart, .alerts, .sources .heading, .source { padding: 14px; }
  .source { grid-template-columns: 1fr 1.3fr .8fr; font-size: 13px; gap: 14px 7px; }
  .dataset { grid-column: 1 / -1; font-size: 14px; }
  .legend { gap: 7px; }
  .legend b { gap: 3px; }
  .chart .detail { font-size: 12px; }
  .detail span { order: 1; flex-basis: 100%; text-align: left; }
}
@container (max-width: 352px) {
  .heading { gap: 5px; }
  .stats .stat-icon { width: 23px; height: 23px; }
  .legend span { display: none; }
}
</style>
