<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'

import { batchSeconds, type Batch, type Overview } from './operations'
import MonitorScreen from './MonitorScreen.vue'
const props = defineProps<{
  screen?: boolean
  spaces: { slug: string, name: string, canManageReleases: boolean }[]
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
const emit = defineEmits<{
  close: []
  inspect: [slug: string, panel: 'runs' | 'quality' | 'assets' | 'releases', batch?: number, dataset?: string]
}>()
const scope = ref('')
const data = ref<Overview>()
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
    if (!current.signal.aborted) data.value = result
  } catch {
    if (!current.signal.aborted) {
      data.value = undefined
      failed.value = true
    }
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}
function changeScope() {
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
      <h1>运行总览</h1>
      <small v-if="data">{{ stamp(data.asOf) }} 更新 · 每 30 秒刷新</small>
      <select v-model="scope" aria-label="总览工作空间" @change="changeScope">
        <option value="">全部运维空间</option>
        <option v-for="s in props.spaces" :key="s.slug" :value="s.slug">{{ s.name }}</option>
      </select>
      <button class="secondary" :disabled="loading" @click="load">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 10A8 8 0 1 0 19 16M20 4v6h-6"/></svg>刷新
      </button>
    </header>
    <p v-if="failed" class="notice" role="alert">暂时无法读取总览，请刷新重试或从下方进入工作空间。</p>
    <p v-else-if="!data" class="notice" role="status">正在汇总运行信息…</p>
    <template v-else>
      <div class="stats">
        <div class="panel">
          <span><svg viewBox="0 0 24 24"><path d="m2 7 10-5 10 5-10 5ZM2 12l10 5 10-5M2 17l10 5 10-5"/></svg>已发布指标</span>
          <strong>{{ metrics }}</strong><small>{{ data.sources.length }} 个登记数据集</small>
        </div>
        <div class="panel">
          <span><svg viewBox="0 0 24 24"><path d="M2 12h5l3-9 4 18 3-9h5"/></svg>近期成功批次</span>
          <strong>{{ succeeded }} <i>/ {{ batches.length }}</i></strong>
          <small>{{ batches.length - succeeded - running }} 次失败或中断 · {{ running }} 次运行中</small>
        </div>
        <div class="panel">
          <span><svg viewBox="0 0 24 24"><path d="M12 2 3 6v5q0 7 9 11 9-4 9-11V6ZM8 12l3 3 5-6"/></svg>质量检查通过</span>
          <strong>{{ checks ? passed : '—' }} <i v-if="checks">/ {{ checks }}</i></strong>
          <small>各数据集最新批次</small>
        </div>
        <div class="panel" :class="{ warning: alerts.length }">
          <span><svg viewBox="0 0 24 24"><path d="M10 4Q12 1 14 4l8 14q1 3-2 3H4q-3 0-2-3ZM12 9v5m0 3v.3"/></svg>当前告警</span>
          <strong>{{ alerts.length }}</strong><small>{{ alerts.filter(a => !a.severity).length }} 项运行或质量异常</small>
        </div>
      </div>
      <div class="middle">
        <section class="panel chart" aria-label="批次耗时">
          <div class="heading"><h2>批次耗时</h2><small>最近 {{ batches.length }} 次 · 秒</small></div>
          <template v-if="selected">
            <div class="plot">
            <div class="axis" aria-hidden="true"><span>{{ peak }}</span><span>{{ peak / 2 }}</span><span>0</span></div>
            <div class="graph" @mouseleave="hover = undefined">
              <button v-for="b in batches" :key="b.batchId" :data-status="b.status"
                :class="{ active: selected.batchId === b.batchId }"
                :aria-label="'批次 #' + b.batchId + ' ' + names[b.status] + ' ' + durationText(b)"
                @mouseenter="hover = b.batchId" @focus="hover = b.batchId" @blur="hover = undefined"
                @click="emit('inspect', b.workspaceId, 'runs', b.batchId)">
                <span :style="{ height: Math.max(3, duration(b) / peak * 100) + '%' }"></span>
              </button>
            </div>
            </div>
            <div class="legend"><span>较早</span><b>成功</b><b>失败或中断</b><b>运行中</b><span>最新</span></div>
            <button class="detail" @click="emit('inspect', selected.workspaceId, 'runs', selected.batchId)">
              <strong>#{{ selected.batchId }} · {{ spaces.get(selected.workspaceId)?.name }}</strong>
              <span>{{ stamp(selected.startedAt) }}</span>
              <strong>{{ names[selected.status] }} · {{ durationText(selected) }} ↗</strong>
            </button>
          </template>
          <p v-else>尚无运行记录</p>
        </section>
        <section class="panel alerts" aria-label="当前告警">
          <div class="heading"><h2>当前告警</h2><small>{{ alerts.length }} 项</small></div>
          <div class="issues">
            <button v-for="item in alerts" :key="item.detail + item.title" @click="item.action()">
              <span :class="{ red: item.severity === 0 }">!</span>
              <div><strong>{{ item.title }}</strong><small>{{ item.detail }}</small></div>
              <span>→</span>
            </button>
            <p v-if="!alerts.length">{{ data.sources.length ? '当前没有待处理告警' : '尚无登记数据集' }}</p>
          </div>
        </section>
      </div>
      <section class="panel sources" aria-label="数据源与发布">
        <div class="heading"><h2>数据源与发布</h2><small>北京时间</small></div>
        <p v-if="!data.sources.length">当前范围还没有登记数据集。</p>
        <div v-for="{ dataset: d, state: s } in data.sources" :key="d.workspaceId + '/' + d.datasetId" class="source">
          <div><strong>{{ d.name }}</strong><small>{{ s?.connector ?? '来源待确认' }} · {{ d.datasetId }}</small></div>
          <div><small>最新批次</small><button v-if="s" @click="emit('inspect', d.workspaceId, 'runs', s.batchId)">#{{ s.batchId }} · {{ names[s.status] }}</button><span v-else>尚未运行</span></div>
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
.overview { display: grid; gap: 16px; margin-bottom: 14px; font-size: 14px; container-type: inline-size; }
header, .heading, header button, .detail, .legend, .links, .stats span { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
header { margin-bottom: 5px; }
h1 { font-size: 30px; margin-right: auto; }
h2 { font-size: 17px; }
small { display: block; color: var(--muted); font-size: 12px; }
select { border: 1px solid var(--border); background: white; color: inherit; border-radius: 8px; padding: 8px 12px; }
button:not(.secondary) { border: 0; background: transparent; color: var(--accent-dark); padding: 0; font-weight: 600; }
button:not(.secondary):hover { color: var(--accent); }
svg { width: 17px; height: 17px; fill: none; stroke: currentColor; stroke-linejoin: round; stroke-linecap: round; stroke-width: 1.8; }
.panel { padding: 18px 20px; }
.stats, .middle { display: grid; gap: 14px; grid-template-columns: repeat(4, minmax(0,1fr)); }
.stats span { color: var(--muted); font-size: 13px; gap: 7px; }
.stats strong { display: block; font-size: 32px; font-variant-numeric: tabular-nums; margin: 3px 0; line-height: 1.4; }
.stats i { font-size: 17px; color: var(--muted); font-style: normal; font-weight: 500; }
.stats svg { color: var(--accent); }
.stats .warning { background: #fffaf1; border-color: #ecdfc4; }
.warning strong, .warning svg { color: #a85210; }
.middle { grid-template-columns: minmax(0,1.6fr) minmax(285px,1fr); }
.heading { justify-content: space-between; margin-bottom: 10px; }
.plot { display: grid; grid-template-columns: auto 1fr; gap: 8px; padding-top: 5px; }
.axis { display: flex; flex-direction: column; justify-content: space-between; text-align: right; line-height: 0; font-size: 11px; color: var(--muted); }
.graph { height: 108px; display: flex; gap: 3px; justify-content: center; align-items: stretch; background: repeating-linear-gradient(to top, #e5ece9 0 1px, transparent 1px 50%); border-top: 1px solid #e5ece9; }
.graph button { min-width: 0; flex: 1; display: flex; align-items: end; justify-content: center; }
.graph button.active { background: #e6f2ec88; }
.graph span { width: 88%; max-width: 36px; border-radius: 4px 4px 1px 1px; background: #279582; }
.graph .active span { outline: 2px solid #143d34; outline-offset: 1px; }
.graph button:is([data-status="FAILED"], [data-status="INTERRUPTED"]) span, .legend b:nth-of-type(2)::before { background: #d97144; }
.graph button[data-status="RUNNING"] span, .legend b:nth-of-type(3)::before { background: #517cc8; }
.legend { font-size: 11px; margin: 8px 0 12px; color: var(--muted); justify-content: center; }
.legend span:first-child { margin-right: auto; }
.legend span:last-child { margin-left: auto; }
.legend b { font-weight: 500; }
.legend b::before { content: ''; display: inline-block; height: 8px; width: 8px; background: #279582; border-radius: 2px; margin-right: 4px; }
button.detail { width: 100%; padding: 9px 12px; border-radius: 8px; background: #f1f7f4; font-size: 13px; justify-content: space-between; }
.detail span { font-weight: 400; color: var(--muted); }
.issues { max-height: 195px; overflow: auto; }
.issues button { display: flex; gap: 10px; text-align: left; align-items: center; width: 100%; padding: 15px 0; color: inherit; }
.issues button + button, .source { border-top: 1px solid var(--border); }
.issues small { margin-top: 4px; font-weight: 400; }
.issues button span:first-child { background: #fff0d7; color: #a35916; border-radius: 50%; width: 26px; line-height: 26px; text-align: center; flex: none; }
.issues button span.red:first-child { background: #ffe5dc; color: #a43b18; }
.issues button span:last-child { margin-left: auto; }
.sources { padding-bottom: 4px; }
.source { display: grid; grid-template-columns: 1.45fr 1fr 1.1fr .7fr auto; gap: 12px; padding: 13px 0; align-items: center; font-size: 13px; overflow-wrap: anywhere; }
.source small { margin: 2px 0; }
.links { gap: 14px; }
.links button:hover, .source button:hover { text-decoration: underline; }
.spaces { margin-top: 6px; }
@container (max-width: 820px) {
  .source { grid-template-columns: 1.5fr repeat(3,1fr); }
  .links { grid-column: 1/-1; }
  .stats .panel { padding: 14px; }
  .stats { gap: 8px; }
  .middle { grid-template-columns: 1fr; }
}
@container (max-width: 630px) {
  .stats { grid-template-columns: repeat(2, minmax(0,1fr)); }
  .panel { padding: 14px; }
  .stats strong { font-size: 27px; }
  .source { grid-template-columns: 1fr 1fr; }
  .graph { gap: 1px; }
  header small { width: 100%; order: 3; }
  header { gap: 7px; }
  h1 { font-size: 22px; }
  select, header .secondary { font-size: 12px; padding: 6px 7px; }
  .legend { gap: 5px; }
}
</style>
