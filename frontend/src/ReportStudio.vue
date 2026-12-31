<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onMounted, ref, watch } from 'vue'
import ReportShares from './ReportShares.vue'

const ReportChart = defineAsyncComponent(() => import('./ReportChart.vue'))
const props = defineProps<{
  initialJob?: number
  spaces: { slug: string, canManageAccess: boolean, canManageReleases: boolean }[]
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
defineEmits<{ sources: [] }>()
const allowed = computed(() => props.spaces.some(w => w.slug === 'retail' && w.canManageAccess && w.canManageReleases))
interface Source {
  jobId: number
  planId: number | null
  connectionName: string
  sourceTable: string
  rowCount: number
  finishedAt: string
}
interface Column { field: string, label: string, type: string }
interface Table { source: Source, columns: Column[] }
const chartTypes = { BAR: '柱状图', LINE: '折线图', TABLE: '表格' }
const operations = { COUNT: '记录数', DISTINCT: '去重计数', SUM: '求和', AVG: '平均值', MIN: '最小值', MAX: '最大值' }
type Op = keyof typeof operations
interface Metric { name: string, op: Op, field: string | null }
interface Definition {
  jobId: number
  followLatest: boolean
  dimension: string | null
  metrics: Metric[]
  chart: keyof typeof chartTypes
  join: { jobId: number, key: string, foreignKey: string } | null
}
interface Report { id: number, name: string, revision: number, definition: Definition }
interface Directory { sources: Source[], nextBefore: number | null, reports: Report[] }
interface Preview {
  source: Source
  lookup: Source | null
  queriedAt: string
  rows: { dimension: string | null, values: (string | null)[] }[]
  truncated: boolean
}

const root = '/api/v1/reports'
const main = ref<Table>()
const lookup = ref<Table>()
const joinLeft = ref('')
const joinRight = ref('')
const follow = ref(false)
const dimension = ref('')
const metrics = ref<Metric[]>([])
const chart = ref<keyof typeof chartTypes>('BAR')
const sources = ref<Source[]>([])
const nextBefore = ref<number | null>(null)
const reports = ref<Report[]>([])
const selected = ref<Report>()
const sharing = ref(false)
const title = ref('')
const busy = ref(false)
const loaded = ref(false)
const error = ref('')
const message = ref('')
const preview = ref<Preview>()
const plotted = ref('')
const baseline = ref('')
const dialog = ref<HTMLDialogElement>()
const results = ref<HTMLElement>()
const failure = ref<HTMLElement>()
const confirmation = ref<{ prompt: string, action: () => Promise<void> }>()
const formatTime = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Shanghai',
})
const time = (v: string) => formatTime.format(new Date(v))
const sourceLabel = (s: Source) => {
  const file = s.sourceTable === 'upload' && / · [a-f0-9]{8}$/.test(s.connectionName)
  const label = file ? s.connectionName.replace(/ · [a-f0-9]{8}$/, '') : s.connectionName + ' / ' + s.sourceTable
  return '#' + s.jobId + ' · ' + label + ' · ' + time(s.finishedAt)
}
const fieldLabel = (f: Column) => f.field === f.label || /^column_\d+$/.test(f.field) ? f.label : f.label + ' → ' + f.field
const allFields = computed(() => [
  ...main.value?.columns ?? [],
  ...(lookup.value?.columns ?? []).map(c => ({ ...c, field: 'lookup.' + c.field, label: '关联表 · ' + fieldLabel(c) })),
])
const label = (field: string) => {
  const col = allFields.value.find(f => f.field === field)
  return col ? field.startsWith('lookup.') ? col.label : fieldLabel(col) : '全部记录'
}
const numbers = computed(() => allFields.value.filter(c => ['numeric', 'int4', 'int8'].includes(c.type)))
const candidates = (op: Op) => op === 'DISTINCT' ? allFields.value : numbers.value
const joinType = computed(() => main.value?.columns.find(c => c.field === joinLeft.value)?.type)
const joinKeys = computed(() => lookup.value?.columns.filter(c => c.type === joinType.value) ?? [])
const lookupMeasure = computed(() => metrics.value.some(m => m.field?.startsWith('lookup.') && ['SUM', 'AVG'].includes(m.op)))
const definition = computed<Definition>(() => ({
  jobId: main.value?.source.jobId ?? 0, followLatest: follow.value, dimension: dimension.value || null,
  metrics: metrics.value, chart: chart.value,
  join: lookup.value ? { jobId: lookup.value.source.jobId, key: joinLeft.value, foreignKey: joinRight.value } : null,
}))
const signature = computed(() => JSON.stringify({ ...definition.value, chart: undefined }))
const state = computed(() => JSON.stringify([title.value, definition.value]))
const dirty = computed(() => baseline.value !== '' && state.value !== baseline.value)
watch(state, () => { if (dirty.value) message.value = '' })
const result = computed(() => plotted.value === signature.value ? preview.value : undefined)
const categories = computed(() => result.value?.rows.map(r => dimension.value ? r.dimension ?? '（空值）' : '全部记录') ?? [])
const issue = computed(() => {
  if (lookup.value && (!joinLeft.value || !joinRight.value)) return '请选择类型相同的关联字段。'
  if (metrics.value.some(m => !m.name.trim())) return '每个指标都需要名称。'
  if (new Set(metrics.value.map(m => m.name.trim())).size !== metrics.value.length) return '请为每个指标使用不同名称。'
  if (metrics.value.some(m => m.op !== 'COUNT' && !candidates(m.op).some(c => c.field === m.field))) return '请选择有效的指标字段。'
  return ''
})

const errors: Record<string, string> = {
  'HTTP 400': '配置无效，请检查字段、名称和计算方式。',
  'HTTP 403': '当前账号已无报表设计权限。',
  'HTTP 404': '未找到可用快照，请刷新列表并重新选择。',
  'HTTP 409': '名称重复、保存版本变化或底表不可用。请核对名称并刷新列表。',
  'HTTP 413': '分组字段或数值过长，请改选字段。',
  'HTTP 422': '关联表的匹配字段有重复值。请选用唯一键，以免重复计算。',
  'HTTP 429': '报表查询繁忙，请稍后重试。',
  'HTTP 504': '本次查询超时，请减少指标或换用较小的快照。',
}
async function act(work: () => Promise<void>) {
  if (busy.value || !allowed.value) return
  busy.value = true
  error.value = message.value = ''
  try {
    await work()
  } catch (e) {
    const code = e instanceof Error ? e.message : ''
    if (code === 'HTTP 403') {
      sources.value = []
      reports.value = []
      main.value = lookup.value = undefined
      selected.value = preview.value = undefined
    }
    error.value = errors[code] ?? '暂时无法完成操作，请刷新列表后重试。'
    await nextTick()
    failure.value?.scrollIntoView({ block: 'nearest' })
  } finally {
    busy.value = false
  }
}

const post = <T,>(path: string, body: unknown) => props.request<T>(root + path, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})
async function describe(id: number) {
  const table = await props.request<Table>(root + '/sources/' + id)
  if (!sources.value.some(s => s.jobId === id)) sources.value.push(table.source)
  return table
}

function metricName(m: Metric) {
  const names = new Set(metrics.value.filter(item => item !== m).map(item => item.name))
  const base = (m.field ? Array.from(label(m.field)).slice(0, 14).join('') + ' ' : '') + operations[m.op]
  let name = base
  for (let index = 2; names.has(name); index++) name = base + ' ' + index
  return name
}

function createMetric(): Metric {
  const used = new Set(metrics.value.map(m => m.field))
  const next = numbers.value.find(c => !used.has(c.field) && !c.field.startsWith('lookup.') && !/(^|_)id$|编号|编码/i.test(c.label))
  const metric: Metric = { name: '', op: next ? 'SUM' : 'COUNT', field: next?.field ?? null }
  metric.name = metricName(metric)
  return metric
}

function resetFields() {
  dimension.value = main.value?.columns.find(c => !['numeric','int4','int8'].includes(c.type))?.field ?? ''
  metrics.value = []
  metrics.value = [createMetric()]
  preview.value = undefined
}

async function chooseMain(id: number) {
  main.value = await describe(id)
  follow.value = false
  lookup.value = undefined
  resetFields()
}

async function chooseLookup(id: number) {
  lookup.value = id ? await describe(id) : undefined
  const matching = main.value?.columns.find(c => lookup.value?.columns.some(l => l.type === c.type && l.label === c.label))
  joinLeft.value = matching?.field ?? main.value?.columns[0]?.field ?? ''
  matchKey()
  if (dimension.value.startsWith('lookup.')) dimension.value = ''
  metrics.value = metrics.value.filter(m => !m.field?.startsWith('lookup.'))
  if (!metrics.value.length) metrics.value.push(createMetric())
  preview.value = undefined
}

function matchKey() {
  const left = main.value?.columns.find(c => c.field === joinLeft.value)
  joinRight.value = joinKeys.value.find(c => c.label === left?.label)?.field ?? ''
}

function retarget(m: Metric, event: Event, change: 'field' | 'op') {
  const auto = m.name === metricName(m)
  const value = (event.target as HTMLSelectElement).value
  if (change === 'op') {
    m.op = value as Op
    if (m.op === 'COUNT') m.field = null
    else if (!candidates(m.op).some(c => c.field === m.field)) m.field = candidates(m.op)[0]?.field ?? null
  } else m.field = value
  if (auto) m.name = metricName(m)
}

async function refresh(append = false) {
  const page = await props.request<Directory>(root + (append ? '?before=' + nextBefore.value : ''))
  const all = [...page.sources, ...(main.value ? [main.value.source] : []), ...(lookup.value ? [lookup.value.source] : [])]
  if (append) all.push(...sources.value)
  sources.value = [...new Map(all.map(s => [s.jobId, s])).values()].sort((a,b) => b.jobId - a.jobId)
  nextBefore.value = page.nextBefore
  reports.value = page.reports
  loaded.value = true
  if (!main.value && sources.value.length) await load(undefined, props.initialJob)
}

async function query(scroll = true) {
  preview.value = undefined
  preview.value = await post<Preview>('/preview', definition.value)
  plotted.value = signature.value
  if (scroll && window.innerWidth < 850) {
    await nextTick()
    results.value?.scrollIntoView({ block: 'start' })
  }
}

async function load(report?: Report, sourceId?: number) {
  const def = report?.definition
  const next = await describe(def?.jobId ?? sourceId ?? sources.value[0].jobId)
  const joined = def?.join ? await describe(def.join.jobId) : undefined
  selected.value = report
  title.value = report?.name ?? ''
  main.value = next
  lookup.value = joined
  chart.value = def?.chart ?? 'BAR'
  joinLeft.value = def?.join?.key ?? ''
  joinRight.value = def?.join?.foreignKey ?? ''
  follow.value = def?.followLatest ?? false
  resetFields()
  if (def) {
    dimension.value = def.dimension ?? ''
    metrics.value = def.metrics.map(m => ({ ...m }))
  }
  baseline.value = state.value
  if (def) await query(false)
}

function ask(prompt: string, action: () => Promise<void>) {
  confirmation.value = { prompt, action }
  dialog.value?.showModal()
}

function open(report?: Report) {
  const action = () => load(report)
  if (dirty.value) ask('当前报表有未保存的更改，继续将放弃更改。', action)
  else void act(action)
}

function selectReport(event: Event) {
  const dropdown = event.target as HTMLSelectElement
  const report = reports.value.find(r => r.id === Number(dropdown.value))
  dropdown.value = String(selected.value?.id ?? 0)
  open(report)
}

async function save(copy: boolean) {
  const update = !copy && selected.value ? { id: selected.value.id, revision: selected.value.revision } : {}
  const saved = await post<Report>('', { ...update, name: title.value.trim(), definition: definition.value })
  selected.value = saved
  title.value = saved.name
  reports.value = [saved, ...reports.value.filter(r => r.id !== saved.id)]
  baseline.value = state.value
  message.value = '已保存「' + saved.name + '」 · 版本 ' + saved.revision
}

function archive() {
  const report = selected.value
  if (!report) return
  ask('归档「' + report.name + '」并停止所有共享？源表及同步任务会保留。', async () => {
    await post('/' + report.id + '/archive', { revision: report.revision })
    reports.value = reports.value.filter(r => r.id !== report.id)
    selected.value = undefined
    title.value = ''
    message.value = '已归档，当前配置可另存为新报表。'
    baseline.value = state.value
  })
}

function download() {
  if (!result.value) return
  const rows = [[label(dimension.value), ...metrics.value.map(m => m.name)],
    ...result.value.rows.map((row, i) => [categories.value[i], ...row.values])]
  const body = rows.map(row => row.map(value => {
    let text = value ?? ''
    if (/^[\s]*[=+@\-]/.test(text) && !/^-?\d+(\.\d+)?$/.test(text)) text = "'" + text
    return '"' + text.replaceAll('"', '""') + '"'
  }).join(',')).join('\r\n')
  const url = URL.createObjectURL(new Blob(['\ufeff', body], { type: 'text/csv;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'report-' + result.value.source.jobId + '.csv'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
const picked = (e: Event) => Number((e.target as HTMLSelectElement).value)
onMounted(() => act(() => refresh()))
</script>

<template>
  <section class="studio" aria-label="报表设计">
    <header>
      <div>
        <h1>报表设计</h1>
        <p class="intro">基于已导入的快照汇总全表数据，仅供接入管理员使用。</p>
      </div>
      <button class="secondary" :disabled="busy" @click="act(() => refresh())">刷新列表</button>
    </header>
    <p v-if="!allowed" class="notice" role="alert">请联系管理员申请数据接入和报表权限。</p>
    <p v-else-if="error" class="notice" role="alert" ref="failure">{{ error }}</p>
    <p v-else-if="message" class="message" role="status">{{ message }}</p>
    <p v-else-if="busy && !loaded" class="notice" role="status">正在加载快照…</p>
    <div v-if="allowed && loaded && !sources.length && !error" class="panel blank">
      <h2>从第一张快照开始</h2>
      <p>导入 CSV、Excel 文件或完成一次数据库同步，再选择分组字段和指标。</p>
      <button class="primary" @click="$emit('sources')">前往数据源接入</button>
    </div>
    <fieldset v-else-if="allowed && loaded && sources.length" :disabled="busy">
      <div class="library panel">
        <label>我的报表
          <select :value="selected?.id ?? 0" @change="selectReport">
            <option value="0">新建报表</option>
            <option v-for="r in reports" :key="r.id" :value="r.id">{{ r.name }} · v{{ r.revision }}</option>
          </select>
        </label>
        <label>报表名称<input v-model="title" maxlength="80" placeholder="例如 各门店库存汇总" @input="message = ''"></label>
        <div class="controls">
          <span v-if="dirty" class="dirty">未保存</span>
          <button v-if="selected" class="quiet" @click="archive">归档</button>
          <button v-if="selected" class="secondary" :disabled="dirty || follow" @click="message = ''; sharing = true">管理共享</button>
          <button v-if="selected" class="secondary" :disabled="!result || !title.trim() || selected.name === title.trim()" @click="act(() => save(true))">另存为</button>
          <button class="secondary" @click="open()">新建</button>
          <button class="primary" :disabled="!result || !title.trim() || !!issue || (!!selected && !dirty)"
            @click="act(() => save(false))">{{ selected ? '保存更改' : '保存报表' }}</button>
        </div>
        <small v-if="selected && (dirty || follow)" class="share-note">
          {{ dirty ? '保存更改后，原版本的所有共享将失效。' : '' }}
          {{ follow ? '要共享统计结果，请取消跟随计划并保存固定快照。' : '请在保存后重新选择接收成员。' }}
        </small>
      </div>
      <div class="canvas">
        <div class="builder panel">
          <header>
            <h2>数据模型</h2>
            <button v-if="nextBefore !== null" class="quiet" @click="act(() => refresh(true))">加载更早快照</button>
          </header>
          <label>主表快照
            <select :value="main?.source.jobId ?? 0" @change="e => {const id=picked(e); act(() => chooseMain(id))}">
              <option value="0" disabled>选择快照</option>
              <option v-for="s in sources" :key="s.jobId" :value="s.jobId">{{ sourceLabel(s) }}</option>
            </select>
          </label>
          <template v-if="main">
            <small>{{ main.source.rowCount.toLocaleString() }} 行 · {{ main.columns.length }} 列 · 北京时间</small>
            <label v-if="main.source.planId" class="check"><input type="checkbox" v-model="follow">跟随计划 #{{ main.source.planId }} 最新成功快照</label>
            <label>关联表快照
              <select :value="lookup?.source.jobId ?? 0" @change="e => {const id=picked(e); act(() => chooseLookup(id))}">
                <option value="0">不关联</option>
                <option v-for="s in sources" :key="s.jobId" :value="s.jobId">{{ sourceLabel(s) }}</option>
              </select>
            </label>
            <div v-if="lookup" class="join">
              <div class="pair">
                <label>主表字段<select v-model="joinLeft" @change="matchKey">
                  <option v-for="c in main.columns" :key="c.field" :value="c.field">{{ fieldLabel(c) }}</option>
                </select></label>
                <label>关联表唯一键<select v-model="joinRight">
                  <option disabled value="">{{ joinKeys.length ? '选择关联字段' : '无同类型字段' }}</option>
                  <option v-for="c in joinKeys" :key="c.field" :value="c.field">{{ fieldLabel(c) }}</option>
                </select></label>
              </div>
              <small>保留主表全部记录，关联表固定为所选快照。重复键会阻止查询。</small>
            </div>
            <label>分组字段<select v-model="dimension">
              <option value="">不分组 · 全表汇总</option>
              <option v-for="c in allFields" :key="c.field" :value="c.field">
                {{ label(c.field) }}{{ c.type === 'timestamptz' ? ' · 按北京时间分日' : '' }}
              </option>
            </select></label>
            <header class="measure-head">
              <h2>指标 <small>{{ metrics.length }} / 4</small></h2>
              <button class="quiet" :disabled="metrics.length >= 4" @click="metrics.push(createMetric())">＋ 添加指标</button>
            </header>
            <div v-for="(m,i) in metrics" :key="i" class="measure">
              <div class="metric-name">
                <input v-model="m.name" maxlength="40" :aria-label="'指标名称 ' + (i+1)" placeholder="指标名称">
                <button v-if="metrics.length > 1" class="remove" :aria-label="'移除指标 ' + (i+1)" @click="metrics.splice(i,1)">×</button>
              </div>
              <div class="pair">
                <select :value="m.op" :aria-label="'计算方式 ' + (i+1)" @change="retarget(m, $event, 'op')">
                  <option v-for="(n,op) in operations" :key="op" :value="op" :disabled="op!=='COUNT' && !candidates(op).length">{{ n }}</option>
                </select>
                <select :value="m.field ?? ''" :aria-label="'指标字段 ' + (i+1)" :disabled="m.op==='COUNT'" @change="retarget(m, $event, 'field')">
                  <option v-if="m.op==='COUNT'" value="">全部记录</option>
                  <option v-for="c in m.op==='COUNT' ? [] : candidates(m.op)" :key="c.field" :value="c.field">{{ label(c.field) }}</option>
                </select>
              </div>
            </div>
            <p v-if="issue" role="alert">{{ issue }}</p>
            <p v-if="lookupMeasure" class="warning">关联表数值按匹配的主表记录逐行统计。多个主表记录命中同一键时，该值会多次计入。</p>
            <button class="primary run" :disabled="!!issue" @click="act(() => query())">{{ busy ? '处理中…' : '预览报表' }}</button>
          </template>
        </div>
        <section class="panel output" ref="results" aria-label="报表预览">
          <header>
            <h2>{{ title || '报表预览' }}</h2>
            <div class="toggle">
              <button v-for="(value,kind) in chartTypes" :key="kind" :aria-pressed="kind===chart" @click="chart=kind">{{ value }}</button>
            </div>
          </header>
          <template v-if="result">
            <p class="meta">主表 #{{ result.source.jobId }} · {{ result.source.rowCount.toLocaleString() }} 行
              <span v-if="result.lookup"> · 关联表 #{{ result.lookup.jobId }}</span> · 查询于 {{ time(result.queriedAt) }}</p>
            <p class="warning" v-if="result.truncated">分组超过 200 个，仅显示和导出按分组字段升序排列的前 200 个。</p>
            <div v-if="!result.rows.length" class="blank">当前快照没有可展示的记录。</div>
            <template v-else>
              <ReportChart v-if="chart !== 'TABLE'" :labels="categories" :columns="metrics.map(m => m.name)"
                :values="result.rows.map(r => r.values)" :kind="chart" />
              <header class="detail-title">
                <h3>聚合明细 <small>{{ result.rows.length }} 行</small></h3>
                <button class="secondary" @click="download">导出 CSV</button>
              </header>
              <div class="scroll" tabindex="0">
                <table aria-label="报表聚合结果">
                  <thead><tr><th>{{ label(dimension) }}</th><th v-for="m in metrics" :key="m.name">{{ m.name }}</th></tr></thead>
                  <tbody><tr v-for="(row,i) in result.rows" :key="i">
                    <th scope="row">{{ categories[i] }}</th>
                    <td v-for="(v,k) in row.values" :key="k">{{ v ?? '—' }}</td>
                  </tr></tbody>
                </table>
              </div>
              <small>图表按近似数值绘制，核对请以明细表为准。空值显示为 —。</small>
            </template>
          </template>
          <div v-else class="blank">
            <svg viewBox="0 0 128 90" width="128" fill="none" aria-hidden="true">
              <rect x="8" y="9" width="112" height="72" rx="9" fill="var(--accent-pale)"/>
              <path d="M23 27H105M23 46H105M23 65H105" stroke="var(--border)" stroke-dasharray="3 3" />
              <path d="M32 62V49M52 62V35M72 62V42M92 62V25" stroke="var(--accent)" stroke-width="10" stroke-linecap="round" opacity=".65"/>
            </svg>
            <h3>{{ preview ? '配置已更改' : '选择分组与指标' }}</h3>
            <p>点击「预览报表」查看结果。保存后可从「我的报表」打开，再次查询快照。</p>
          </div>
        </section>
      </div>
    </fieldset>
    <ReportShares v-if="sharing && selected" :report="selected" :request="request" @close="sharing = false"
      @denied="sharing = false; act(() => refresh())" />
    <dialog ref="dialog" aria-label="确认报表操作">
      <p>{{ confirmation?.prompt }}</p>
      <div class="controls">
        <button class="secondary" @click="dialog?.close()">取消</button>
        <button class="primary" @click="dialog?.close(); if (confirmation) act(confirmation.action)">确认继续</button>
      </div>
    </dialog>
  </section>
</template>

<style scoped>
.studio { font-size: 14px; container-type: inline-size; overflow-wrap: anywhere; }
header, .controls, .metric-name, .check { display: flex; align-items: center; gap: 10px; }
header, .controls { justify-content: space-between; flex-wrap: wrap; }
header h1 { font-size: 30px; }
header h2 { font-size: 18px; }
header h3 { font-size: 15px; }
.studio > header { margin-bottom: 18px; }
fieldset { padding: 0; margin: 0; border: none; min-width: 0; }
.panel { padding: 20px; min-width: 0; }
.library, .canvas, .pair { display: grid; gap: 14px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.library { grid-template-columns: minmax(140px, 1fr) minmax(150px, 1.1fr) auto; align-items: end; padding-block: 14px; }
.controls { justify-content: flex-end; gap: 8px; }
.share-note { grid-column: 1 / -1; color: #824914; }
.canvas { margin-top: 16px; grid-template-columns: minmax(295px, 30%) minmax(0, 1fr); align-items: start; }
.builder > * + * { margin-top: 14px; }
.measure-head { border-top: 1px solid var(--border); padding-top: 15px; margin-top: 20px; }
label { display: grid; gap: 6px; font-weight: 550; font-size: 13px; min-width: 0; }
input:not([type=checkbox]), select {
  width: 100%; text-overflow: ellipsis; min-width: 0; border: 1px solid var(--border);
  padding: 8px; border-radius: 7px; background: var(--paper); color: inherit; font-weight: 400;
}
input[type=checkbox] { margin: 0; accent-color: var(--accent); }
.check { color: var(--accent-dark); }
.measure, .join { background: #f4f7fc; padding: 11px; border-radius: 10px; }
.pair { margin-top: 8px; gap: 6px; grid-template-columns: minmax(0, .85fr) minmax(0, 1.2fr); }
.join .pair { margin-top: 0; }
.join small, .output > small, .builder > small { display: block; margin-top: 8px; }
small, .meta, .blank, .dirty { color: var(--muted); font-size: 13px; font-weight: 400; }
.dirty { color: #905413; }
.quiet, .remove, .toggle button { border: none; border-radius: 6px; background: transparent; padding: 5px 6px; color: var(--accent-dark); font-size: 13px; }
.remove { font-size: 22px; line-height: 1; color: var(--muted); }
.quiet:hover, .remove:hover { background: var(--accent-pale); }
.run { width: 100%; }
.toggle { padding: 3px; border-radius: 8px; background: #edf1f7; display: inline-flex; }
.toggle button { color: var(--muted); padding-inline: 10px; }
.toggle button[aria-pressed=true] { color: var(--accent-dark); background: var(--paper); box-shadow: 0 1px 4px #2336521a; font-weight: 600; }
.blank { display: grid; gap: 12px; min-height: 365px; place-content: center; justify-items: center; text-align: center; }
.blank p { max-width: 285px; line-height: 1.8; }
.blank h3 { color: var(--ink, #172a43); font-weight: 600; }
.meta { margin: 12px 0 20px; }
.message, .warning { background: var(--accent-pale); color: var(--accent-dark); padding: 12px 16px; border-radius: 8px; }
.warning { color: #824914; background: #fff4e3; margin-bottom: 14px; }
.message, .notice { margin-bottom: 12px; scroll-margin-top: 84px; }
p[role=alert] { color: #a53828; }
.output { scroll-margin-top: 84px; }
.detail-title { margin: 18px 0 10px; }
.scroll { overflow: auto; max-height: 390px; border-radius: 8px; border: 1px solid var(--border); }
table { width: 100%; border-collapse: collapse; text-align: right; font-variant-numeric: tabular-nums; font-size: 13px; }
thead { background: #f4f7fc; position: sticky; top: 0; }
th, td { text-align: right; padding: 10px 14px; font-weight: 500; white-space: nowrap; }
thead th { font-weight: 600; color: var(--muted); }
th:first-child { text-align: left; }
tbody tr { border-top: 1px solid var(--border); }
tbody tr:hover { background: var(--accent-pale); }
dialog { padding: 24px; border: none; color: inherit; border-radius: 14px; width: min(390px, 92vw); }
dialog::backdrop { background: #14243d70; }
dialog p { margin-bottom: 20px; }
@container (max-width: 860px) {
  .library { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .controls { grid-column: 1 / -1; }
  .panel { padding: 14px; }
}
@container (max-width: 700px) {
  .canvas { grid-template-columns: minmax(0, 1fr); }
  .blank { min-height: 230px; }
}
@container (max-width: 460px) {
  .library { grid-template-columns: minmax(0, 1fr); }
  .controls button { font-size: 13px; padding-inline: 10px; }
}
</style>
