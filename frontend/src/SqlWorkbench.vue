<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

interface Dataset {
  id: string
  name: string
  scopeDimension: string
  scopeLabel: string
  scopes: string[]
  metrics: { id: string, name: string, unit: string }[]
  defaultRange: { from: string, to: string } | null
}
interface Result {
  columns: string[]
  rows: (string | number | null)[][]
  releaseId: number
  elapsedMs: number
  dataAsOf: string
  coverage: { status: string, staleReason: string | null }
}
interface History {
  sql: string
  datasetId: string
  releaseId: number
  rowCount: number
  elapsedMs: number
  createdAt: string
}
const props = defineProps<{
  spaces: { slug: string, name: string }[]
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
const workspace = ref(props.spaces[0].slug)
const params = computed(() => '?workspaceId=' + encodeURIComponent(workspace.value))
const tables = ref<Dataset[]>([])
const tableId = ref('')
const table = computed(() => tables.value.find(t => t.id === tableId.value))
const sql = ref('')
const editor = ref<HTMLTextAreaElement>()
const history = ref<History[]>([])
const showHistory = ref(false)
const result = ref<Result>()
const error = ref('')
const busy = ref(false)
const historyFailed = ref(false)
const messages: Record<string, string> = {
  'HTTP 400': '语句或字段无效。请检查双引号、日期和行数，或重新载入示例。',
  'HTTP 403': '没有该表或数据范围的查询权限，请刷新目录。',
  'HTTP 409': '所选日期没有完整发布，请按表中覆盖日期调整。',
  'HTTP 429': '当前查询较多，请稍后重试。',
  'HTTP 504': '数仓查询超时，请缩小日期范围后重试。',
}
const time = (value: string) => new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })
function edit(text: string) {
  sql.value = text
  result.value = undefined
  error.value = ''
  showHistory.value = false
}
function example() {
  const t = table.value
  if (!t) return
  const dates = t.defaultRange
  edit('SELECT biz_date,\n       ' + t.metrics.slice(0, 3).map(m => '"' + m.id + '"').join(',\n       ') +
    '\nFROM ' + t.id + (dates ? "\nWHERE biz_date BETWEEN '" + dates.from + "' AND '" + dates.to + "'" : '') +
    '\nORDER BY biz_date DESC\nLIMIT 90;')
}
function insert(value: string) {
  const el = editor.value
  if (!el) return
  el.setRangeText(value, el.selectionStart, el.selectionEnd, 'end')
  edit(el.value)
  el.focus()
}
async function recent() {
  historyFailed.value = false
  try {
    history.value = await props.request<History[]>('/api/v1/sql/history' + params.value)
  } catch {
    history.value = []
    historyFailed.value = true
  }
}
async function load() {
  busy.value = true
  edit('')
  tables.value = []
  history.value = []
  try {
    tables.value = await props.request<Dataset[]>('/api/v1/metric-datasets' + params.value)
    tableId.value = tables.value[0]?.id ?? ''
    example()
    await recent()
  } catch { error.value = '无法读取数据表，请刷新目录。' }
  finally { busy.value = false }
}
async function run() {
  if (busy.value || !sql.value.trim()) return
  busy.value = true
  edit(sql.value)
  try {
    result.value = await props.request<Result>('/api/v1/sql/query', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ workspaceId: workspace.value, sql: sql.value }),
    })
    await recent()
  } catch (e) {
    error.value = messages[e instanceof Error ? e.message : ''] ?? '未能获取查询结果，请稍后重试。'
  } finally { busy.value = false }
}
onMounted(load)
</script>

<template>
  <section class="studio" aria-label="SQL 工作台">
    <header>
      <h1>SQL 工作台</h1>
      <select v-model="workspace" aria-label="查询工作空间" :disabled="busy" @change="load">
        <option v-for="s in spaces" :key="s.slug" :value="s.slug">{{ s.name }}</option>
      </select>
      <button class="secondary" :disabled="busy" @click="load">刷新目录</button>
    </header>
    <div class="layout">
      <section class="panel schema">
        <h2>已授权日表</h2>
        <select v-if="tables.length" v-model="tableId" aria-label="选择日表" :disabled="busy" @change="example">
          <option v-for="t in tables" :key="t.id" :value="t.id">{{ t.id }}</option>
        </select>
        <template v-if="table">
          <strong>{{ table.name }}</strong>
          <small v-if="table.defaultRange">{{ table.defaultRange.from }} 至 {{ table.defaultRange.to }}</small>
          <small v-else>暂无发布</small>
          <h3>字段 · 点击插入</h3>
          <button :disabled="busy" @click="insert('biz_date')"><code>biz_date</code><small>业务日期</small></button>
          <button v-for="m in table.metrics" :key="m.id" :disabled="busy" @click="insert('&quot;' + m.id + '&quot;')">
            <code>{{ m.id }}</code><small>{{ m.name }} · {{ m.unit === 'CNY' ? '元' : m.unit }}</small>
          </button>
          <h3>{{ table.scopeLabel }}筛选 · {{ table.scopeDimension }}</h3>
          <div class="chips">
            <button v-for="scope in table.scopes" :key="scope" :disabled="busy"
              @click="insert(table.scopeDimension + &quot; = '&quot; + scope.replaceAll(&quot;'&quot;, &quot;''&quot;) + &quot;'&quot;)">{{ scope }}</button>
          </div>
        </template>
        <p v-else-if="!busy">没有可查询的数据表。</p>
      </section>
      <div class="main">
        <section class="panel code">
          <header>
            <h2>查询编辑器</h2>
            <button class="secondary" :disabled="busy || !table" @click="example">载入示例</button>
            <button class="primary" :disabled="busy || !sql.trim()" @click="run">{{ busy ? '加载中…' : '▶ 运行查询' }}</button>
          </header>
          <div class="editor">
            <pre aria-hidden="true">{{ sql.split('\n').map((_,i) => i+1).join('\n') }}</pre>
            <textarea ref="editor" v-model="sql" maxlength="4000" aria-label="SQL 编辑器" spellcheck="false" wrap="off"
              :disabled="busy" @input="result = undefined; error = ''" @keydown.ctrl.enter.prevent="run" @keydown.meta.enter.prevent="run"
              @scroll="($event.target as HTMLElement).previousElementSibling!.scrollTop = ($event.target as HTMLElement).scrollTop"></textarea>
          </div>
          <details>
            <summary>只读 SELECT · 最多 90 天 / 90 行 · Ctrl + Enter 执行</summary>
            <p>每行按业务日汇总。日期可用 BETWEEN，范围可用等号，两者用 AND 连接。支持 ORDER BY 和 LIMIT。未指定日期时读取最新覆盖的最多 90 天。</p>
            <p>可对日值使用 SUM、AVG、MIN、MAX、COUNT，不能与普通字段混选。跨日去重和加权平均请使用指标看板。</p>
            <button v-if="table?.metrics.length" class="secondary" :disabled="busy" @click="edit('SELECT AVG(&quot;' + table.metrics[0].id + '&quot;) FROM ' + table.id + ';')">载入日均值示例</button>
          </details>
        </section>
        <section class="panel output">
          <header>
            <button :aria-pressed="!showHistory" @click="showHistory = false">查询结果</button>
            <button :aria-pressed="showHistory" @click="showHistory = true">我的历史 · {{ history.length }}</button>
          </header>
          <template v-if="showHistory">
            <p v-if="historyFailed">历史记录加载失败，请刷新目录。</p>
            <p v-else-if="!history.length">暂无成功执行的查询。</p>
            <button v-for="h in history" :key="h.createdAt" class="record" :disabled="busy" @click="tableId = h.datasetId; edit(h.sql)">
              <small>{{ time(h.createdAt) }} · 版本 #{{ h.releaseId }} · {{ h.rowCount }} 行 · 点击载入</small>
              <code>{{ h.sql }}</code>
            </button>
          </template>
          <p v-else-if="error" role="alert" class="stale-note">{{ error }}</p>
          <template v-else-if="result">
            <p role="status">{{ result.rows.length }} 行 · {{ result.elapsedMs }} ms · 版本 #{{ result.releaseId }} · 数据截至 {{ time(result.dataAsOf) }}</p>
            <p v-if="result.coverage.status === 'STALE'" class="stale-note">{{ result.coverage.staleReason === 'RELEASE_PINNED' ? '当前使用回滚版本' : result.coverage.staleReason === 'REFRESH_FAILED' ? '最近刷新失败，显示上次发布数据' : '源数据已过期' }}</p>
            <div class="grid" tabindex="0">
              <table aria-label="SQL 查询结果">
                <thead><tr><th v-for="c in result.columns" :key="c">{{ c }}</th></tr></thead>
                <tbody><tr v-for="(row,i) in result.rows" :key="i"><td v-for="(v,j) in row" :key="j">{{ v ?? 'NULL' }}</td></tr></tbody>
              </table>
            </div>
          </template>
          <p v-else>{{ busy ? '正在请求数据…' : '运行查询后在此查看结果。' }}</p>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
.studio,.main,.schema { display:grid; gap:16px; min-width:0; align-content:start; font-size:14px }
.layout { display:grid; grid-template-columns:minmax(210px,24%) minmax(0,1fr); gap:16px; align-items:start }
header,.chips { display:flex; flex-wrap:wrap; gap:10px; align-items:center }
h1,h2 { margin-right:auto }
h1 { font-size:30px }
h2 { font-size:17px }
h3,small,details,.output p { font-size:13px; color:var(--muted) }
.panel { padding:18px; min-width:0 }
.schema { gap:8px; grid-template-columns:minmax(0,1fr) }
.schema button,.record,.output header button { border:0; background:none; color:var(--accent-dark); text-align:left; padding:7px; border-radius:6px }
.schema button:hover,.record:hover,.chips button,.output header button[aria-pressed=true] { background:var(--accent-pale) }
.schema button:disabled { opacity:.65 }
.schema h3 { margin-top:10px; border-top:1px solid var(--border); padding-top:14px }
code,small { display:block; overflow-wrap:anywhere }
select { min-width:0; border:1px solid var(--border); padding:8px; background:white; border-radius:8px; color:inherit }
.editor { display:grid; grid-template-columns:auto minmax(0,1fr); margin:14px 0; background:#122e2b; border-radius:10px; overflow:hidden }
pre,textarea { margin:0; padding:15px; font:14px/1.8 Consolas,monospace; height:249px; color:#ddf8ed; border:0; background:transparent; resize:none }
pre { overflow:hidden; color:#80aaa0; background:#102724; text-align:right }
textarea:focus { outline-offset:-3px }
summary { cursor:pointer }
details p,.output p { margin:12px 0 }
.grid { overflow:auto; max-height:400px }
table { border-collapse:collapse; width:100%; white-space:nowrap; font:13px/1.6 Consolas,monospace }
td,th { text-align:right; border-bottom:1px solid var(--border); padding:9px 12px }
td:first-child,th:first-child { text-align:left }
th { background:#edf5f2; position:sticky; top:0 }
.record { display:grid; width:100%; margin-top:8px; gap:4px }
.record code { overflow:hidden; white-space:nowrap; text-overflow:ellipsis }
@media(max-width:900px) { .layout { grid-template-columns:minmax(0,1fr) } .schema { grid-template-columns:repeat(2,minmax(0,1fr)) } .schema h3,.schema .chips { grid-column:1/-1 } }
@media(max-width:540px) { .panel { padding:12px } h1 { font-size:23px } textarea,pre { font-size:12px; padding:10px } .code h2 { width:100% } }
</style>
