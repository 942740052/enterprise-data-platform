<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'

const props = defineProps<{ request: <T>(url: string, init?: RequestInit) => Promise<T> }>()
defineEmits<{ close: [], report: [job: number] }>()

interface Profile { id: string, name: string, schema: string, tables: Record<string, string> }
interface Source { id: number, name: string, profile: string, enabled: boolean }
type Catalog = Record<string, { name: string, type: string }[]>
type Status = 'QUEUED' | 'FAILED' | 'SUCCEEDED'
interface Snapshot {
  id: number
  connectionId: number
  sourceTable: string
  mapping: Record<string, string>
}
interface Plan extends Snapshot {
  name: string
  intervalHours: number
  enabled: boolean
  revision: number
  nextRunAt: string | null
  lastJobId: number | null
  lastStatus: Status | null
}
interface Job extends Snapshot {
  target: string
  createdAt: string
  status: Status
  rowCount: number | null
  errorCode: string | null
  planId: number | null
  scheduledFor: string | null
}
interface Directory { profiles: Profile[], connections: Source[], plans: Plan[], jobs: Job[] }

const root = '/api/v1/intake'
const statuses = { QUEUED: '等待或执行中', SUCCEEDED: '同步成功', FAILED: '同步失败' }
const errors: Record<string, string> = {
  CSV_INVALID: 'CSV 内容无效，请检查编码、字段数和行数。',
  DISABLED: '连接已停用', PLAN_PAUSED: '计划已暂停', ACCESS_REVOKED: '操作权限已撤销',
  INVALID_MAPPING: '字段不匹配', CONNECTION_FAILED: '连接异常', COPY_FAILED: '写入暂存表失败',
  PROFILE_CHANGED: '连接预设已更改，请重新核对来源与字段映射。',
}
const time = (v: string) => new Date(v).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
const schedule = (hours: number) => hours ? '每 ' + hours + ' 小时' : '仅手动'
const empty = (): Directory => ({ profiles: [], connections: [], plans: [], jobs: [] })
const directory = ref<Directory>(empty())
const connections = computed(() => new Map(directory.value.connections.map(c => [c.id, c])))
const plans = computed(() => new Map(directory.value.plans.map(p => [p.id, p])))
const selected = ref(0)
const source = computed(() => connections.value.get(selected.value))
const preset = ref('')
const profile = computed(() => directory.value.profiles.find(p => p.id === (source.value?.profile ?? preset.value)))
const affected = computed(() => directory.value.plans.filter(p => p.connectionId === selected.value && p.enabled).length)
const name = ref('')
const table = ref('')
const catalog = ref<Catalog>()
const fields = ref<{ name: string, type: string, target: string, checked: boolean }[]>([])
const mapping = computed(() => Object.fromEntries(fields.value.filter(c => c.checked).map(c => [c.name, c.target])))
const targets = computed(() => Object.values(mapping.value))
const reserved = ['oid', 'ctid', 'xmin', 'xmax', 'cmin', 'cmax', 'tableoid']
const issue = computed(() => {
  if (!targets.value.length) return '至少选择一个字段。'
  if (targets.value.some(t => !/^[a-z][a-z0-9_]{0,47}$/.test(t) || reserved.includes(t)))
    return '目标列名须以小写字母开头，最多 48 位，仅限小写字母、数字和下划线，不能使用系统字段。'
  if (new Set(targets.value).size !== targets.value.length) return '目标列名不能重复。'
  return ''
})
const editingPlan = ref(false)
const planName = ref('')
const interval = ref(0)
const planInput = ref<HTMLInputElement>()
const notice = ref<HTMLElement>()
const message = ref('')
const error = ref('')
const busy = ref(false)
const loading = ref(false)
const dialog = ref<HTMLDialogElement>()
const confirmation = ref<{ title: string, text: string, button: string, action: () => Promise<void> }>()
const pending = computed(() => directory.value.jobs.some(j => j.status === 'QUEUED') ||
  directory.value.plans.some(p => p.lastStatus === 'QUEUED'))
const scheduled = computed(() => directory.value.plans.some(p => p.nextRunAt !== null))
const csvMode = ref(false)
const csvFile = ref<File>()
const csvName = ref('')
const csvKey = ref('')
const csvInput = ref<HTMLInputElement>()
const csvReady = ref<number>()
const fileResult = computed(() => directory.value.jobs.find(j => j.id === csvReady.value))
const workbook = ref<File>()
const sheets = ref<string[]>([])
const sheet = ref('')
const sample = ref<string[][]>([])
const reading = ref(false)
let previewWorker: Worker | undefined
let previewTimeout: number
function stopPreview() {
  previewWorker?.terminate()
  previewWorker = undefined
  window.clearTimeout(previewTimeout)
  reading.value = false
}
function chooseFile(file = csvInput.value?.files?.[0], selectedSheet?: string) {
  stopPreview()
  clearNotice()
  csvKey.value = ''
  csvReady.value = undefined
  csvFile.value = undefined
  sample.value = []
  workbook.value = file
  if (!selectedSheet) {
    sheets.value = []
    sheet.value = ''
    csvName.value = file?.name.replace(/\.(csv|xlsx)$/i, '').slice(0, 39) ?? ''
  }
  if (!file) return
  if (!file.size || file.size > 8388608 || !/\.(csv|xlsx)$/i.test(file.name)) {
    error.value = '请选择非空且不超过 8 MB 的 CSV 或 XLSX 文件。'
    return
  }
  reading.value = true
  const worker = new Worker(new URL('./intakePreview.worker.ts', import.meta.url), { type: 'module' })
  previewWorker = worker
  worker.onmessage = ({ data }) => {
    if (previewWorker !== worker) return
    stopPreview()
    sheets.value = data.sheets ?? []
    sheet.value = data.sheet ?? ''
    sample.value = data.sample ?? []
    csvFile.value = data.csv
    error.value = data.error ?? ''
  }
  const failed = () => {
    if (previewWorker !== worker) return
    stopPreview()
    error.value = '文件预览失败，请另存为较小的 UTF-8 CSV 文件后重试。'
  }
  worker.onerror = failed
  previewTimeout = window.setTimeout(failed, 20000)
  worker.postMessage({ file, sheet: selectedSheet })
}
async function sendFile() {
  if (!csvFile.value || !csvName.value.trim()) return
  const body = new FormData()
  csvKey.value ||= crypto.randomUUID()
  body.append('requestKey', csvKey.value)
  body.append('name', csvName.value.trim())
  body.append('file', csvFile.value)
  try {
    const saved = await props.request<{id:number}>(root + '/files', { method: 'POST', body })
    csvReady.value = saved.id
    csvFile.value = undefined
    workbook.value = undefined
    sample.value = []
    sheets.value = []
    if (csvInput.value) csvInput.value.value = ''
    csvName.value = ''
    message.value = '已提交文件，任务 #' + saved.id
    await refresh()
  } catch (e) {
    if (e instanceof Error && e.message === 'HTTP 400') error.value = '请检查 CSV 文件。首行应包含不重复的列名，使用英文逗号分隔。'
    else throw e
  }
}

function clearNotice() {
  message.value = error.value = ''
}

function changeConnection() {
  clearNotice()
  name.value = ''
  catalog.value = undefined
  fields.value = []
  editingPlan.value = false
}

function chooseTable(id: string, previous?: Record<string, string>) {
  clearNotice()
  table.value = id
  fields.value = (catalog.value?.[id] ?? []).map(c => ({
    ...c, checked: !previous || Object.hasOwn(previous, c.name), target: previous?.[c.name] ?? c.name,
  }))
  editingPlan.value = false
  planName.value = ''
  interval.value = 0
}

function showPlanForm(hours = 0) {
  editingPlan.value = true
  interval.value = hours
  nextTick(() => planInput.value?.focus())
}

const post = <T,>(path: string, body: unknown) => props.request<T>(root + path, {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
})

// A retry of an unacknowledged submission must keep the same key and payload.
let retry: { signature: string, key: string } | undefined
async function submit(path: string, body: object) {
  const signature = JSON.stringify([path, body])
  if (retry?.signature !== signature) retry = { signature, key: crypto.randomUUID() }
  const result = await post<{ id: number }>(path, { ...body, requestKey: retry.key })
  retry = undefined
  return result.id
}

function failed(e: unknown) {
  const code = e instanceof Error ? e.message : ''
  if (code === 'HTTP 403') {
    directory.value = empty()
    selected.value = 0
    changeConnection()
    error.value = '无接入管理权限。'
  } else if (code === 'HTTP 409') {
    error.value = '名称重复、已有任务在执行或配置已变化，请刷新后核对。'
  } else if (code === 'HTTP 502') {
    error.value = '连接测试失败，请核对服务端只读凭据和表结构。'
  } else if (code === 'HTTP 400' || code === 'HTTP 404') {
    error.value = '连接、计划或字段配置无效，请刷新后重新检查。'
  } else {
    error.value = '未能确认操作结果，请刷新记录或重试。'
  }
}

let generation = 0
async function refresh() {
  const ticket = ++generation
  loading.value = true
  try {
    const data = await props.request<Directory>(root)
    if (ticket !== generation) return
    directory.value = data
    if (!data.profiles.length) csvMode.value = true
    if (!data.profiles.some(p => p.id === preset.value)) preset.value = data.profiles[0]?.id ?? ''
    if (selected.value && (!source.value?.enabled || !profile.value)) {
      catalog.value = undefined
      editingPlan.value = false
    }
  } catch (e) {
    if (ticket !== generation) return
    if (e instanceof Error && e.message === 'HTTP 403') failed(e)
    else error.value = '连接与任务列表读取失败，请刷新。'
  } finally {
    if (ticket === generation) loading.value = false
  }
}

async function act(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  generation++
  loading.value = false
  clearNotice()
  dialog.value?.close()
  try {
    await action()
  } catch (e) {
    failed(e)
  } finally {
    busy.value = false
    await nextTick()
    if (error.value) notice.value?.scrollIntoView({ block: 'nearest' })
    else if (editingPlan.value && message.value) planInput.value?.focus()
  }
}

function confirm(title: string, text: string, button: string, action: () => Promise<void>) {
  confirmation.value = { title, text, button, action }
  nextTick(() => dialog.value?.showModal())
}

async function testConnection() {
  if (!profile.value) return
  catalog.value = undefined
  catalog.value = await post<Catalog>('/test', { profile: profile.value.id })
  chooseTable(Object.keys(catalog.value)[0] ?? '')
  message.value = '连接正常，已验证 ' + Object.keys(catalog.value).length + ' 张表的读取权限。'
}

async function register() {
  const saved = await post<Source>('/connections', { name: name.value.trim(), profile: preset.value })
  directory.value.connections.unshift(saved)
  selected.value = saved.id
  message.value = '连接已登记，请核对表和字段映射。'
}

async function toggleSource() {
  const saved = await post<Source>('/enabled', { connectionId: selected.value, enabled: !source.value?.enabled })
  if (source.value) source.value.enabled = saved.enabled
  changeConnection()
  message.value = saved.enabled ? '连接已启用。已暂停的计划需单独启用。' : '连接已停用，关联计划已暂停。'
  await refresh()
}

function stopConnection() {
  confirm('停用「' + source.value?.name + '」',
    '将暂停 ' + affected.value + ' 个已启用计划。尚未开始的同步会失败。已提交的快照保留，进行中的任务请核对最终结果。重新启用连接后，仍需逐一启用计划。',
    '确认停用', toggleSource)
}

function task() {
  return { connectionId: selected.value, sourceTable: table.value, mapping: mapping.value }
}

function createJob() {
  confirm('创建一次性同步任务',
    '立即从「' + source.value?.name + '」全量同步 ' + profile.value?.schema + '.' + table.value +
      ' 的 ' + targets.value.length + ' 个字段，写入新的暂存表。',
    '确认执行', async () => {
      const id = await submit('/jobs', task())
      message.value = '已提交任务 #' + id + '，请查看下方同步记录。'
      await refresh()
    })
}

async function savePlan() {
  const id = await submit('/plans', { ...task(), name: planName.value.trim(), intervalHours: interval.value })
  message.value = '已保存计划 #' + id + '「' + planName.value.trim() + '」。可在同步计划中立即执行。'
  editingPlan.value = false
  planName.value = ''
  await refresh()
}

function runPlan(plan: Plan) {
  confirm('立即执行「' + plan.name + '」',
    '使用已保存的字段映射，全量同步 ' + plan.sourceTable + ' 到新的暂存表。定时安排保持不变。',
    '确认执行', async () => {
      const id = await submit('/plans/' + plan.id + '/run', { revision: plan.revision })
      message.value = '已提交任务 #' + id + '，请查看下方同步记录。'
      await refresh()
    })
}

function togglePlan(plan: Plan) {
  const verb = plan.enabled ? '暂停' : '启用'
  confirm(verb + '「' + plan.name + '」', plan.enabled
    ? '暂停将阻止新任务及未开始的排队任务。已提交的快照保留，进行中的任务请核对最终结果。'
    : '将重新检查连接与字段映射。启用后执行频率为「' + schedule(plan.intervalHours) + '」。',
    '确认' + verb, async () => {
      await post('/plans/' + plan.id + '/enabled', { enabled: !plan.enabled, revision: plan.revision })
      message.value = '计划「' + plan.name + '」已' + verb + '。'
      await refresh()
    })
}

async function reuse(item: Plan | Job) {
  const connection = connections.value.get(item.connectionId)
  if (!connection?.enabled) return
  const tables = await post<Catalog>('/test', { profile: connection.profile })
  const columns = tables[item.sourceTable]
  if (!columns || Object.keys(item.mapping).some(key => !columns.some(c => c.name === key))) {
    error.value = '来源结构已变化，无法复用完整映射，请重新选择字段。'
    return
  }
  selected.value = connection.id
  catalog.value = tables
  chooseTable(item.sourceTable, item.mapping)
  const original = 'intervalHours' in item ? item : plans.value.get(item.planId ?? 0)
  showPlanForm(original?.intervalHours)
  message.value = '已复用映射，请核对字段并为新计划命名。'
}

let timer: number
let checks = 0
onMounted(() => {
  void refresh()
  timer = window.setInterval(() => {
    if (document.hidden || busy.value || loading.value || dialog.value?.open) return
    if (pending.value || (scheduled.value && ++checks % 6 === 0)) void refresh()
  }, 2500)
})
onUnmounted(() => {
  stopPreview()
  generation++
  window.clearInterval(timer)
})
</script>

<template>
  <section aria-label="数据源接入" class="intake">
    <header>
      <h1>数据源接入</h1>
      <button class="secondary" :disabled="busy" @click="$emit('close')">返回数据源管理</button>
    </header>
    <p class="intro">导入的快照可用于报表设计。现有看板和发布版本不受影响。</p>
    <nav class="workspace-panels" aria-label="接入方式">
      <button v-if="directory.profiles.length" :aria-pressed="!csvMode" :disabled="busy" @click="csvMode=false;clearNotice()">PostgreSQL 连接</button>
      <button :aria-pressed="csvMode" :disabled="busy" @click="csvMode=true;clearNotice()">导入 CSV / Excel</button>
    </nav>
    <div ref="notice">
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-else-if="message && !(csvMode && fileResult && fileResult.status !== 'QUEUED')" role="status">{{ message }}</p>
    </div>
    <section v-show="csvMode" class="panel file-box" aria-label="CSV 文件导入">
      <h2>导入业务数据</h2>
      <p>支持 UTF-8 CSV 和 Excel 工作簿（.xlsx）。首行填写列名，最多 64 列、10 万行，原文件和转换后的 CSV 均限 8 MB。</p>
      <label>选择 CSV 文件或 Excel 工作簿<input ref="csvInput" type="file" :disabled="busy" accept=".csv,.xlsx" @change="chooseFile()"></label>
      <p v-if="reading" role="status">正在本机读取文件…</p>
      <template v-if="sheets.length">
        <label>工作表<select v-model="sheet" :disabled="busy || reading" @change="chooseFile(workbook, sheet)">
          <option v-for="item in sheets" :key="item">{{ item }}</option>
        </select></label>
        <small>仅上传所选工作表转换成的 CSV。公式使用已保存的结果，编号请用文本格式保存。请先核对预览。</small>
      </template>
      <div v-if="sample.length" class="sample" tabindex="0" aria-label="文件预览">
        <table>
          <caption>本机预览 · {{ sample[0].length }} 列 · 前 {{ sample.length - 1 }} 行</caption>
          <thead><tr><th v-for="(field, i) in sample[0]" :key="i">{{ field }}</th></tr></thead>
          <tbody><tr v-for="(row,index) in sample.slice(1)" :key="index">
            <td v-for="(cell,i) in row" :key="i">{{ cell }}</td>
          </tr></tbody>
        </table>
      </div>
      <label>数据名称<input v-model="csvName" maxlength="39" :disabled="busy" placeholder="例如 本月销售明细" @input="csvKey=''"></label>
      <small>空值按缺失处理，列类型自动识别为数值、日期或文本。接入管理员可以对整表进行统计，请确认数据已获授权。</small>
      <header class="actions">
        <button class="primary" :disabled="busy || !csvFile || !csvName.trim()" @click="act(sendFile)">{{ busy ? '正在提交…' : '开始导入' }}</button>
        <template v-if="fileResult?.status === 'SUCCEEDED'">
          <strong class="SUCCEEDED">已导入 {{ fileResult.rowCount }} 行</strong>
          <button class="secondary" @click="$emit('report', fileResult.id)">用此快照创建报表</button>
        </template>
        <strong v-if="fileResult?.status === 'FAILED'" role="alert" class="FAILED">{{ errors[fileResult.errorCode ?? ''] ?? '导入失败，请查看同步记录。' }}</strong>
      </header>
    </section>
    <fieldset v-if="!csvMode" :disabled="busy" class="layout">
      <section class="panel">
        <h2><i>1</i>连接配置</h2>
        <label>已登记连接
          <select v-model="selected" @change="changeConnection">
            <option :value="0">＋ 登记新连接</option>
            <option v-for="s in directory.connections.filter(c => c.profile !== 'csv-upload')" :key="s.id" :value="s.id">
              {{ s.name }}{{ s.enabled ? '' : '（已停用）' }}
            </option>
          </select>
        </label>
        <template v-if="!selected">
          <label>连接预设
            <select v-model="preset" @change="changeConnection">
              <option v-for="p in directory.profiles" :key="p.id" :value="p.id">{{ p.name }}</option>
            </select>
          </label>
          <label>连接名称<input v-model="name" maxlength="50" placeholder="例如 零售交易库" @input="clearNotice"></label>
        </template>
        <div v-if="profile" class="profile">
          <header><strong>PostgreSQL</strong><small>只读</small></header>
          <code>{{ profile.id }} / {{ profile.schema }}</code>
          <small>{{ profile.name }} · {{ Object.keys(profile.tables).length }} 张表</small>
        </div>
        <p v-else class="empty">{{ loading ? '正在读取预设…' : '当前连接预设不可用，请核对服务端配置。' }}</p>
        <header>
          <button v-if="!source || source.enabled" class="primary" :disabled="!profile" @click="act(testConnection)">测试连接</button>
          <button v-if="!source" class="secondary" :disabled="!catalog || !name.trim()" @click="act(register)">登记连接</button>
          <button v-else class="secondary" :disabled="!source.enabled && !profile" @click="source.enabled ? stopConnection() : act(toggleSource)">
            {{ source.enabled ? '停用连接' : '启用连接' }}
          </button>
        </header>
      </section>

      <section class="panel">
        <header><h2><i>2</i>选择源表</h2><small>全量快照 · 单表同步</small></header>
        <template v-if="catalog">
          <div class="tables">
            <button v-for="(cols, t) in catalog" :key="t" :aria-pressed="table === t"
              @click="table !== t && chooseTable(String(t))">
              <strong>{{ profile?.tables[t] ?? t }}</strong><small>{{ t }} · {{ cols.length }} 个字段</small>
            </button>
          </div>
          <header><h2><i>3</i>字段映射</h2><small>已选 {{ targets.length }} / {{ fields.length }}</small></header>
          <div class="field heading"><span>源字段</span><span>字段类型</span><span>暂存区列名</span></div>
          <div v-for="f in fields" :key="f.name" class="field">
            <label><input type="checkbox" v-model="f.checked" @change="clearNotice">{{ f.name }}</label>
            <code>{{ f.type }}</code>
            <input :aria-label="f.name + ' 目标列'" v-model="f.target" maxlength="48" :disabled="!f.checked" @input="clearNotice">
          </div>
          <p v-if="issue" role="alert">{{ issue }}</p>
          <header v-if="!editingPlan" class="actions">
            <small>{{ selected ? '目标 · intake_stage 独立快照表' : '请先登记连接' }}</small>
            <button class="secondary" :disabled="!!issue || !source?.enabled" @click="clearNotice(); showPlanForm()">保存为计划</button>
            <button class="primary" :disabled="!!issue || !source?.enabled" @click="createJob">创建同步任务</button>
          </header>
          <div v-else class="form">
            <h3>新建同步计划</h3>
            <div class="inputs">
              <label>计划名称
                <input ref="planInput" v-model="planName" maxlength="50" placeholder="填写计划名称" @input="clearNotice">
              </label>
              <label>执行频率
                <select v-model="interval" @change="clearNotice">
                  <option v-for="h in [0, 1, 6, 24]" :key="h" :value="h">{{ schedule(h) }}</option>
                </select>
              </label>
            </div>
            <p v-if="interval">保存后 {{ interval }} 小时首次同步，之后每 {{ interval }} 小时执行一次。每次同步会新建一张暂存表。</p>
            <p v-else>保存后可在下方手动执行。每次同步会新建一张暂存表。</p>
            <header class="actions">
              <button class="secondary" @click="editingPlan = false; clearNotice()">取消</button>
              <button class="primary" :disabled="!!issue || !source?.enabled || !planName.trim()" @click="act(savePlan)">确认保存</button>
            </header>
          </div>
        </template>
        <template v-else-if="profile">
          <p v-if="source && !source.enabled" class="empty">连接已停用。启用后可重新测试并配置同步。</p>
          <template v-else>
            <p class="intro">测试连接后，可选择以下预设表中的字段并设置暂存列名。</p>
            <div class="tables">
              <div v-for="(title, key) in profile.tables" :key="key">
                <strong>{{ title }}</strong><small>{{ profile.schema }}.{{ key }}</small>
              </div>
            </div>
            <h2><i>3</i>字段映射</h2>
            <p class="intro">配置完成后，可立即同步一次，或保存为手动或定时执行的计划。</p>
          </template>
        </template>
      </section>
    </fieldset>

    <section v-if="!csvMode" class="panel plans" aria-label="同步计划">
      <header>
        <h2>同步计划 <small>{{ directory.plans.length }}</small></h2>
        <small>全部连接 · 北京时间</small>
        <button class="secondary" :disabled="busy || loading" @click="clearNotice(); refresh()">刷新计划</button>
      </header>
      <p v-if="!directory.plans.length" class="intro">暂无同步计划。登记连接并选择字段后，点击「保存为计划」即可复用映射。</p>
      <article v-for="p in directory.plans" :key="p.id" :aria-label="p.name">
        <div>
          <header>
            <h3>{{ p.name }}</h3>
            <span class="tag" :class="{ active: p.enabled }">{{ p.enabled ? '已启用' : '已暂停' }}</span>
          </header>
          <small>{{ connections.get(p.connectionId)?.name }} / {{ p.sourceTable }} · {{ Object.keys(p.mapping).length }} 个字段</small>
        </div>
        <div>
          <strong>{{ schedule(p.intervalHours) }}</strong>
          <small v-if="!connections.get(p.connectionId)?.enabled">连接已停用</small>
          <small v-else-if="p.nextRunAt">下次 {{ time(p.nextRunAt) }}</small>
          <small v-else>{{ p.enabled ? '按需执行' : '等待启用' }}</small>
        </div>
        <div>
          <strong v-if="p.lastStatus" :class="p.lastStatus">{{ statuses[p.lastStatus] }}</strong>
          <small v-else>暂无执行记录</small>
          <small v-if="p.lastJobId">最近任务 #{{ p.lastJobId }}</small>
        </div>
        <header>
          <button class="secondary" :disabled="busy || !connections.get(p.connectionId)?.enabled" @click="act(() => reuse(p))">复用映射</button>
          <button class="secondary" :disabled="busy || (!p.enabled && !connections.get(p.connectionId)?.enabled)" @click="togglePlan(p)">
            {{ p.enabled ? '暂停计划' : '启用计划' }}
          </button>
          <button class="primary" :disabled="busy || !p.enabled || !connections.get(p.connectionId)?.enabled || p.lastStatus === 'QUEUED'" @click="runPlan(p)">立即执行</button>
        </header>
      </article>
    </section>

    <section class="panel jobs" aria-label="同步记录">
      <header>
        <h2>同步记录</h2><small>最近 30 次 · 北京时间</small>
        <button class="secondary" :disabled="busy || loading" @click="clearNotice(); refresh()">刷新记录</button>
      </header>
      <p v-if="!directory.jobs.length" class="intro">尚未创建接入任务。</p>
      <details v-for="j in directory.jobs" :key="j.id">
        <summary>
          #{{ j.id }} ·
          <template v-if="connections.get(j.connectionId)?.profile === 'csv-upload'">{{ connections.get(j.connectionId)?.name.replace(/ · [a-f0-9]{8}$/, '') }} / 文件导入</template>
          <template v-else>{{ connections.get(j.connectionId)?.name }} / {{ j.sourceTable }}</template>
          <span v-if="j.planId"> · {{ plans.get(j.planId)?.name ?? '计划 #' + j.planId }}</span>
          <b :class="j.status">{{ statuses[j.status] }} {{ j.rowCount !== null ? j.rowCount + ' 行' : '' }}</b>
          <small>{{ j.scheduledFor ? '定时' : j.planId ? '手动' : '单次' }} · {{ time(j.createdAt) }}</small>
        </summary>
        <div class="detail">
          <p v-if="j.scheduledFor">计划执行时间 {{ time(j.scheduledFor) }}</p>
          <p v-if="j.errorCode" class="FAILED">{{ errors[j.errorCode] ?? j.errorCode }}</p>
          <code v-if="j.status === 'SUCCEEDED'">{{ j.target }}</code>
          <button v-if="j.status === 'SUCCEEDED'" class="secondary" @click="$emit('report', j.id)">创建报表</button>
          <div class="pairs"><span v-for="(target, field) in j.mapping" :key="field">{{ field }} → {{ target }}</span></div>
          <button v-if="connections.get(j.connectionId)?.profile !== 'csv-upload'" class="secondary" :disabled="busy || !connections.get(j.connectionId)?.enabled" @click="csvMode=false;act(() => reuse(j))">复用映射</button>
        </div>
      </details>
    </section>

    <dialog ref="dialog" aria-labelledby="intake-confirm-title">
      <template v-if="confirmation">
        <h2 id="intake-confirm-title">{{ confirmation.title }}</h2>
        <p>{{ confirmation.text }}</p>
        <header class="actions">
          <button class="secondary" @click="dialog?.close()">取消</button>
          <button class="primary" @click="act(confirmation.action)">{{ confirmation.button }}</button>
        </header>
      </template>
    </dialog>
  </section>
</template>

<style scoped>
.intake { font-size: 14px; container-type: inline-size; overflow-wrap: anywhere; }
.workspace-panels { margin-top: 20px; }
.file-box { display:grid; grid-template-columns:minmax(0,1fr); gap:15px; min-width:0; }
.sample { overflow:auto; border:1px solid #dce5f2; border-radius:10px; }
.sample table { border-collapse:collapse; width:100%; }
.sample caption, .sample td, .sample th { padding:9px 13px; text-align:left; white-space:pre; max-width:320px; text-overflow:ellipsis; overflow:hidden; }
.sample th { background:var(--accent-pale); }
.sample caption { color:var(--muted); font-size:13px; }
.sample td { border-top:1px solid #edf1f7; }
.file-box label { max-width:580px; margin:0; min-width:0; }
.file-box input[type=file] { padding:16px; background:var(--accent-pale); border:1px dashed var(--accent); }
.file-box input::file-selector-button { border:0; border-radius:5px; background:var(--paper); color:var(--accent-dark); padding:8px 14px; cursor:pointer; }
header, h2, .field label { display: flex; align-items: center; flex-wrap: wrap; gap: 10px; }
h1, h2, .actions small, .profile strong { margin-right: auto; }
h1 { font-size: 30px; }
h2 { font-size: 18px; }
i {
  background: var(--accent-pale); color: var(--accent-dark); border-radius: 50%;
  width: 26px; line-height: 26px; text-align: center; font-size: 15px; font-style: normal;
}
.layout {
  padding: 0; margin: 18px 0; border: 0; min-width: 0; display: grid;
  grid-template-columns: minmax(265px, 30%) minmax(0, 1fr); align-items: start; gap: 18px;
}
.panel { padding: 20px; }
label { display: grid; gap: 6px; margin: 16px 0; }
input:not([type=checkbox]), select {
  font: inherit; min-width: 0; width: 100%; border: 1px solid #ccdcd5;
  padding: 8px; border-radius: 7px; background: white; color: inherit;
}
input[type=checkbox] { accent-color: var(--accent); margin: 0; }
input:disabled { opacity: .45; }
button:disabled { cursor: not-allowed; }
.profile, .form, .empty, p[role] {
  padding: 14px; border-radius: 9px; background: #f0f7f5; margin: 14px 0; color: var(--accent-dark);
}
.profile { display: grid; gap: 6px; }
small, code, .heading { font-size: 13px; color: var(--muted); }
.tables { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(165px, 100%), 1fr)); gap: 10px; margin: 16px 0 24px; }
.tables > * {
  color: inherit; text-align: left; border: 1px solid var(--border);
  border-radius: 10px; background: white; padding: 12px; display: grid; gap: 4px;
}
.tables > div { border-style: dashed; background: #fafcfb; }
.tables button:hover { border-color: var(--accent); }
.tables button[aria-pressed=true] { background: var(--accent-pale); color: var(--accent-dark); border-color: var(--accent); }
.field {
  display: grid; grid-template-columns: 1.25fr 1fr 1.3fr; align-items: center;
  border-bottom: 1px solid var(--border); gap: 8px; padding: 6px 0;
}
.field label { margin: 0; }
.field input:not([type=checkbox]) { padding: 6px 8px; }
.heading, .actions { margin-top: 14px; }
.actions { justify-content: flex-end; }
.inputs { display: grid; grid-template-columns: 2fr 1fr; gap: 12px; }
.inputs label { min-width: 0; margin: 12px 0; }
.form { margin-bottom: 0; }
.form p { font-size: 13px; color: var(--muted); }
p[role=alert], .FAILED { color: #a53b1b; }
p[role=alert] { background: #fff2e5; }
.jobs { margin-top: 18px; }
article, details { border-top: 1px solid var(--border); margin-top: 14px; padding-top: 14px; }
article { display: grid; align-items: center; gap: 14px; grid-template-columns: 1.3fr 1fr .67fr auto; }
article > div > small { display: block; margin-top: 3px; }
article > header { justify-content: end; gap: 6px; }
article button { font-size: 13px; padding: 7px 10px; }
.tag, h2 small { color: var(--muted); background: #eff3f1; border-radius: 6px; padding: 3px 7px; font-size: 12px; }
.tag.active { background: var(--accent-pale); color: var(--accent-dark); }
summary { cursor: pointer; }
summary b, summary small { margin-left: 16px; }
.SUCCEEDED { color: var(--accent); }
.detail { display: grid; justify-items: start; gap: 12px; background: #f7faf9; padding: 12px; border-radius: 8px; margin-top: 10px; }
.pairs { display: flex; gap: 4px 16px; flex-wrap: wrap; }
dialog { width: min(440px, 94vw); padding: 24px; border: 0; border-radius: 16px; color: inherit; }
dialog::backdrop { background: #132d286b; }
dialog p { margin-top: 12px; color: var(--muted); }
@container (max-width: 860px) {
  .layout { grid-template-columns: minmax(0, 1fr); }
  .panel { padding: 14px; }
  article { grid-template-columns: 1.3fr 1fr .7fr; }
  article > header { grid-column: 1 / -1; justify-content: start; }
}
@container (max-width: 520px) {
  .field { grid-template-columns: repeat(2, minmax(0, 1fr)); font-size: 12px; }
  .field:not(.heading) { row-gap: 0; }
  .field input:not([type=checkbox]) { grid-area: 1 / 2 / 3 / 3; }
  .field code { grid-area: 2 / 1 / 3 / 2; padding-left: 23px; font-size: 11px; }
  .field.heading span:nth-child(2) { display: none; }
  .tables > * { padding: 8px; }
  .tables { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .tables > :only-child { grid-column: 1 / -1; }
  .inputs { grid-template-columns: minmax(0, 1fr); gap: 0; margin: 10px 0; }
  .inputs label { margin: 4px 0; }
  .actions small { width: 100%; }
  .actions button, article button { padding-inline: 8px; }
  .plans > header > small, .jobs > header > small { order: 1; width: 100%; }
  article { grid-template-columns: 1.4fr 1fr; gap: 10px; }
  article > div:first-child { grid-column: 1 / -1; }
  summary b, summary small { display: block; margin: 5px 0; }
}
</style>
