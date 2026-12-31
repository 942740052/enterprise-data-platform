<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { snapshotLabel, type Overview, type Page, type Source, type SnapshotSource } from './operations'
import IntakeCenter from './IntakeCenter.vue'

const props = defineProps<{
  intake?: boolean
  spaces: { slug: string, name: string, canManageReleases:boolean, canManageAccess:boolean }[]
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
defineEmits<{
  report: [job: number]
  intake: [enabled: boolean]
  inspect: [slug: string, panel: 'assets' | 'runs' | 'quality', batch?: number, dataset?: string]
}>()
const sources = ref<Source[]>([])
const snapshots = ref<SnapshotSource[]>([])
const snapshotMode = ref(false)
const before = ref<number | null>(null)
const snapshotError = ref(false)
const fetching = ref(false)
const snapshotQuery = ref('')
const filtered = computed(() => snapshots.value.filter(s =>
  ('#' + s.jobId + ' ' + snapshotLabel(s)).toLowerCase().includes(snapshotQuery.value.trim().toLowerCase())))
async function loadSnapshots(append = false) {
  if (fetching.value || !canIntake.value) return
  fetching.value = true
  snapshotError.value = false
  if (!append) {
    snapshots.value = []
    before.value = null
  }
  try {
    const page = await props.request<{ sources: SnapshotSource[], nextBefore: number | null }>(
      '/api/v1/reports' + (append ? '?before=' + before.value : ''))
    snapshots.value.push(...page.sources)
    before.value = page.nextBefore
  } catch {
    snapshots.value = []
    before.value = null
    snapshotError.value = true
  } finally {
    fetching.value = false
  }
}
function showSnapshots() {
  snapshotMode.value = true
  void loadSnapshots()
}
const canIntake = computed(()=>props.spaces.some(w=>w.slug==='retail' && w.canManageAccess && w.canManageReleases))
const keyword = ref('')
const picked = ref('')
const page = ref<Page>()
const loading = ref(false)
const failed = ref(false)
const historyError = ref(false)
const busy = ref(false)
const key = (s: Source) => s.dataset.workspaceId + '/' + s.dataset.datasetId
const workspace = (s: Source) => props.spaces.find(w => w.slug === s.dataset.workspaceId)?.name
const matches = computed(() => sources.value.filter(s =>
  [workspace(s), s.dataset.name, key(s), s.state?.connector].join(' ').toLowerCase().includes(keyword.value.trim().toLowerCase())))
const current = computed(() => matches.value.find(s => key(s) === picked.value) ?? matches.value[0])
const modes = { snapshot: '全量快照', incremental: '增量同步', partition_snapshot: '分区快照' }
const status = { RUNNING: '运行中', SUCCEEDED: '成功', FAILED: '失败', INTERRUPTED: '中断' }
const stale: Record<string, string> = { SOURCE_LAG: '源数据已过期', REFRESH_FAILED: '刷新失败', RELEASE_PINNED: '已回滚' }
const time = (s: string) => new Date(s).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })

async function refresh() {
  loading.value = true
  failed.value = false
  sources.value = []
  try {
    sources.value = (await props.request<Overview>('/api/v1/overview')).sources
    if (canIntake.value && !sources.value.length) snapshotMode.value = true
    if (snapshotMode.value) await loadSnapshots()
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

let sequence = 0
async function history(before?: number) {
  const ticket = ++sequence
  const source = current.value
  if (!before) page.value = undefined
  historyError.value = false
  busy.value = !!source
  if (!source) return
  const { workspaceId, datasetId } = source.dataset
  const params = new URLSearchParams({ workspaceId, datasetId, limit: '6' })
  if (before) params.set('before', String(before))
  try {
    const next = await props.request<Page>('/api/v1/pipeline-runs?' + params)
    if (sequence === ticket) page.value = { runs: [...(page.value?.runs ?? []), ...next.runs], nextBefore: next.nextBefore }
  } catch {
    if (sequence === ticket) historyError.value = true
  } finally {
    if (sequence === ticket) busy.value = false
  }
}
watch(current, () => history())
onMounted(() => { if (!props.intake || !canIntake.value) void refresh() })
</script>

<template>
  <IntakeCenter v-if="intake && canIntake" :request="request" @close="$emit('intake', false)" @report="$emit('report', $event)" />
  <section v-else aria-label="数据源管理">
    <header><h1 style="margin-right:auto">数据源管理</h1><button class="secondary" :disabled="loading || fetching" @click="refresh">刷新</button>
      <button v-if="canIntake" class="primary" @click="$emit('intake', true)">数据源接入</button>
    </header>
    <nav v-if="canIntake && sources.length" class="workspace-panels" aria-label="数据源类型">
      <button :aria-pressed="!snapshotMode" @click="snapshotMode=false">指标数据集</button>
      <button :aria-pressed="snapshotMode" @click="showSnapshots">接入快照</button>
    </nav>
    <p class="intro">{{ snapshotMode ? '查看成功导入的文件与数据库快照。正在执行或失败的任务可在「数据源接入」查看。' : '按数据集查看接入记录和生效版本。' }}时间均为北京时间。</p>
    <p v-if="loading" class="notice" role="status">正在读取数据源…</p>
    <p v-else-if="failed" class="notice" role="alert">数据源加载失败，请刷新重试。</p>
    <section v-else-if="snapshotMode && canIntake" class="panel snapshots" aria-label="接入快照">
      <header>
        <h2>接入快照</h2>
        <input type="search" v-model="snapshotQuery" aria-label="搜索数据源" placeholder="在已加载的快照中搜索名称或编号">
      </header>
      <p v-if="snapshotError" role="alert">暂时无法读取快照。请刷新重试或核实接入权限。</p>
      <p v-else-if="!filtered.length && !fetching">
        {{ snapshots.length ? '当前列表中没有匹配的快照。' : '还没有成功导入的快照。点击「数据源接入」上传文件或登记数据库。' }}
        <button v-if="snapshotQuery" class="link" @click="snapshotQuery=''">清空搜索</button>
      </p>
      <div class="snapshot" v-for="s in filtered" :key="s.jobId">
        <div><strong>{{ snapshotLabel(s) }}</strong><small>#{{ s.jobId }} · {{ time(s.finishedAt) }}</small></div>
        <span>{{ s.rowCount.toLocaleString() }} 行</span>
        <button class="secondary" @click="$emit('report', s.jobId)">创建报表</button>
      </div>
      <p v-if="fetching" role="status">正在读取快照…</p>
      <button v-else-if="before !== null" class="link" @click="loadSnapshots(true)">加载更早快照</button>
    </section>
    <div v-else class="layout">
      <div class="panel picker">
        <input v-model="keyword" type="search" aria-label="搜索数据源" placeholder="搜索空间、名称或来源类型">
        <button v-for="s in matches" :key="key(s)" :aria-pressed="s === current" @click="picked = key(s)">
          <small>{{ workspace(s) }} · {{ s.state?.connector ?? '来源待确认' }}</small>
          <strong>{{ s.dataset.name }}</strong><code>{{ s.dataset.datasetId }}</code>
        </button>
        <p v-if="!matches.length">暂无匹配的数据源。</p>
      </div>
      <article v-if="current" class="panel">
        <header><h2>{{ current.dataset.name }}</h2>
          <button v-if="current.state?.metricCount" class="secondary" @click="$emit('inspect', current.dataset.workspaceId, 'assets', undefined, current.dataset.datasetId)">查看血缘 →</button>
        </header>
        <dl v-if="current.state">
          <div><dt>接入类型</dt><dd>{{ current.state.connector ?? '待确认' }}</dd></div>
          <div><dt>生效版本</dt><dd>{{ current.state.releaseId ? '#' + current.state.releaseId : '尚未发布' }}</dd></div>
          <div><dt>数据截至</dt><dd>{{ current.state.dataAsOf ? time(current.state.dataAsOf) : '暂无' }}</dd></div>
        </dl>
        <p v-if="current.state?.staleReason" class="stale-note">{{ stale[current.state.staleReason] ?? '数据已过期' }}
          <span v-if="current.state.staleReason === 'SOURCE_LAG'">请核对源端覆盖时间，重复同步同一快照不会推进数据时间。</span>
        </p>
        <h3>同步记录</h3>
        <p v-if="historyError" role="alert">读取记录失败，请刷新重试。</p>
        <p v-else-if="!busy && !page?.runs.length">该数据集还没有运行记录。</p>
        <div v-for="run in page?.runs" :key="run.batchId" class="row">
          <div><button class="link" @click="$emit('inspect', current.dataset.workspaceId, 'runs', run.batchId)">批次 #{{ run.batchId }} ↗</button><small>{{ time(run.startedAt) }}</small></div>
          <div>{{ run.syncMode ? modes[run.syncMode] : '尚未入仓' }}<span v-if="run.inputRows !== null"> · {{ run.inputRows }} 条</span>
            <small v-if="run.upperRevision !== null">位点 {{ run.lowerRevision ?? '起始' }} → {{ run.upperRevision }}</small>
          </div>
          <strong :class="{ bad: ['INTERRUPTED','FAILED'].includes(run.status) }">{{ status[run.status] }}</strong>
          <button v-if="run.hasQualityResults" class="link" @click="$emit('inspect', current.dataset.workspaceId, 'quality', run.batchId)">质量报告</button>
        </div>
        <p v-if="busy" role="status">正在加载同步记录…</p>
        <button v-else-if="page?.nextBefore" class="secondary" @click="history(page.nextBefore)">更多记录</button>
      </article>
    </div>
  </section>
</template>

<style scoped>
section { font-size: 14px; }
header { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
h1 { font-size: 30px; }
.intro { margin-bottom: 22px; }
.snapshots { padding: 18px; display: grid; gap: 14px; overflow-wrap: anywhere; }
.snapshots input { max-width: 330px; }
.snapshot { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; border-top: 1px solid var(--border); padding-top: 14px; }
.snapshot div { flex: 1 1 200px; }
.snapshot small { margin-top: 5px; }
.layout { display: grid; grid-template-columns: minmax(210px,25%) minmax(0,1fr); align-items: start; gap: 18px; }
.picker { padding: 12px; display: grid; gap: 7px; }
input { width: 100%; min-width: 0; padding: 10px; border: 1px solid var(--border); border-radius: 8px; }
.picker button { display: grid; gap: 5px; border: 0; background: transparent; color: inherit; border-radius: 8px; padding: 12px; text-align: left; }
.picker button[aria-pressed=true] { background: var(--accent-pale); color: var(--accent-dark); box-shadow: inset 3px 0 var(--accent); }
.picker button:hover { background: #eff7f3; }
article { padding: 21px; container-type: inline-size; }
dl { display: flex; flex-wrap: wrap; gap: 18px; background: #f4f8f6; border-radius: 10px; padding: 16px; }
dl div { flex: 1 0 auto; }
small, code, dt { display: block; font-size: 12px; color: var(--muted); }
dd { margin: 4px 0 0; font-weight: 600; }
h3 { margin: 20px 0 12px; }
.row { display: grid; align-items: center; grid-template-columns: 1.3fr 1.15fr .6fr auto; border-top: 1px solid var(--border); padding: 13px 0; gap: 8px; }
.row strong, .link { color: var(--accent-dark); }
.row .bad { color: #a43b18; }
.link { padding: 0; background: none; border: 0; text-align: left; font-weight: 600; }
.link:hover { text-decoration: underline; }
@container (max-width: 500px) { .row { grid-template-columns: 1fr 1fr; font-size: 13px; } }
@media (max-width: 850px) { .layout { grid-template-columns: minmax(0,1fr); } article { padding: 14px; } }
</style>
