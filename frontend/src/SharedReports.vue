<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, onUnmounted, ref } from 'vue'

const ReportChart = defineAsyncComponent(() => import('./ReportChart.vue'))
const props = defineProps<{ request: <T>(path: string, init?: RequestInit) => Promise<T> }>()
interface Report { id: number, name: string, owner: string, revision: number }
interface Entry extends Report { sharedAt: string }
interface Result extends Report {
  chart: 'TABLE' | 'LINE' | 'BAR'
  columns: string[]
  grouped: boolean
  rows: { dimension: string | null, values: (string | null)[] }[]
  truncated: boolean
  queriedAt: string
  snapshotAt: string
}

const endpoint = '/api/v1/shared-reports'
const reports = ref<Entry[]>([])
const selected = ref<number>()
const current = computed(() => reports.value.find(report => report.id === selected.value))
const result = ref<Result>()
const categories = computed(() => result.value?.rows.map(row =>
  result.value?.grouped ? row.dimension ?? '（空值）' : '全部记录') ?? [])
const busy = ref(false)
const error = ref('')
const format = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' })
const time = (v: string) => format.format(new Date(v))

let generation = 0
async function load(refresh = true) {
  const ticket = ++generation
  busy.value = true
  error.value = ''
  result.value = undefined
  try {
    if (refresh) {
      const list = await props.request<Entry[]>(endpoint)
      if (generation !== ticket) return
      const previous = selected.value
      reports.value = list
      if (previous !== undefined && !current.value) {
        selected.value = undefined
        error.value = '这份报表的共享已失效。如仍需查看，请联系报表所有者。'
        return
      }
      selected.value ??= list[0]?.id
    }
    const entry = current.value
    if (!entry) return
    const next = await props.request<Result>(endpoint + '/' + entry.id)
    if (generation !== ticket) return
    if (next.revision !== entry.revision || next.id !== entry.id) throw new Error('HTTP 409')
    result.value = next
  } catch (e) {
    if (generation !== ticket) return
    const code = e instanceof Error ? e.message : ''
    if (code === 'HTTP 403' || code === 'HTTP 404') {
      reports.value = []
      selected.value = undefined
      error.value = '无法访问这份报表，共享可能已撤回。请刷新报表或联系报表所有者。'
    } else if (code === 'HTTP 409') {
      error.value = '报表版本有变动，请刷新报表后查看。'
    } else {
      error.value = '暂时无法读取共享报表，请稍后刷新重试。'
    }
  } finally {
    if (generation === ticket) busy.value = false
  }
}

// Discard rendered results while hidden and recheck access on return.
function visibility() {
  if (!document.hidden) { void load(); return }
  generation++
  reports.value = []
  result.value = undefined
}
onMounted(() => { document.addEventListener('visibilitychange', visibility); void load() })
onUnmounted(() => { generation++; document.removeEventListener('visibilitychange', visibility) })
</script>

<template>
  <section class="shared" aria-label="共享报表">
    <header>
      <div>
        <h1>共享报表</h1>
        <p class="intro">查看成员共享给你的固定版本。数据时间以快照为准。</p>
      </div>
      <button class="secondary" :disabled="busy" @click="load()">刷新报表</button>
    </header>
    <div v-if="reports.length" class="chooser panel">
      <label>选择共享报表
        <select v-model="selected" :disabled="busy" @change="load(false)">
          <option :value="undefined" disabled>选择一份报表</option>
          <option v-for="entry in reports" :key="entry.id" :value="entry.id">
            {{ entry.name }} · {{ entry.owner }} · v{{ entry.revision }}
          </option>
        </select>
      </label>
      <p v-if="current">{{ current.owner }} 于 {{ time(current.sharedAt) }} 共享</p>
    </div>
    <p v-if="error" role="alert" class="panel warning">{{ error }}</p>
    <p v-else-if="busy" role="status" class="panel">正在核对共享权限并读取报表…</p>
    <div v-else-if="!reports.length" class="panel empty">
      <svg viewBox="0 0 100 80" width="110" fill="none" aria-hidden="true">
        <rect x="5" y="4" width="90" height="72" rx="10" fill="var(--accent-pale)" />
        <path d="M22 54h56M22 40h56M22 26h56" stroke="var(--border)" stroke-width="2" />
        <path d="M22 49l17-13 19 7 20-21" stroke="var(--accent)" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" />
      </svg>
      <h2>还没有收到报表</h2>
      <p>请联系报表所有者，在「报表设计」中打开「管理共享」并选择你的账号。</p>
    </div>
    <article v-else-if="result" class="panel" aria-label="共享报表详情">
      <header>
        <h2>{{ result.name }}</h2>
        <span>只读 · 版本 {{ result.revision }}</span>
      </header>
      <p>数据快照 {{ time(result.snapshotAt) }} · 查询时间 {{ time(result.queriedAt) }} · 北京时间</p>
      <p v-if="result.truncated" class="warning">分组结果已截断，仅显示前 {{ result.rows.length }} 个分组。</p>
      <p v-if="!result.rows.length">当前报表没有可显示的记录。</p>
      <template v-else>
        <ReportChart v-if="result.chart !== 'TABLE'" :labels="categories" :columns="result.columns"
          :values="result.rows.map(row => row.values)" :kind="result.chart" />
        <h3>聚合明细 <small>{{ result.rows.length }} 行</small></h3>
        <div class="scroll" tabindex="0">
          <table aria-label="共享报表明细">
            <thead><tr>
              <th scope="col">{{ result.grouped ? '分组' : '汇总范围' }}</th>
              <th scope="col" v-for="name in result.columns" :key="name">{{ name }}</th>
            </tr></thead>
            <tbody><tr v-for="(row, i) in result.rows" :key="i">
              <th scope="row">{{ categories[i] }}</th>
              <td v-for="(v, k) in row.values" :key="k">{{ v ?? '—' }}</td>
            </tr></tbody>
          </table>
        </div>
        <small>空值显示为 —。请以明细表中的数值为准。</small>
      </template>
    </article>
  </section>
</template>

<style scoped>
.shared, article { display: grid; grid-template-columns: minmax(0, 1fr); gap: 16px; overflow-wrap: anywhere; }
.panel { padding: clamp(14px, 2vw, 22px); min-width: 0; }
header, .chooser { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; justify-content: space-between; }
label { flex: 1 0 min(280px, 100%); max-width: 560px; min-width: 0; display: grid; gap: 6px; font-weight: 550; }
select { width: 100%; padding: 9px; border-radius: 8px; border: 1px solid var(--border); background: var(--paper); font-weight: 400; text-overflow: ellipsis; }
span { padding: 4px 10px; border-radius: 8px; background: var(--accent-pale); color: var(--accent-dark); font-size: 13px; }
p, small { color: var(--muted); font-weight: 400; font-size: 13px; }
.warning { color: #80460d; background: #fff4e3; border-radius: 8px; padding: 12px 16px; }
.empty { display: grid; justify-items: center; place-content: center; min-height: 320px; text-align: center; gap: 12px; }
.empty p { max-width: 310px; line-height: 1.8; }
.scroll { overflow: auto; max-height: 420px; border: 1px solid var(--border); border-radius: 9px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; font-variant-numeric: tabular-nums; }
th, td { font-weight: 500; text-align: right; white-space: pre; padding: 10px 14px; }
th:first-child { text-align: left; }
thead { position: sticky; top: 0; background: #f4f7fc; color: var(--muted); }
thead th { font-weight: 600; }
tbody tr { border-top: 1px solid var(--border); }
tbody tr:hover { background: var(--accent-pale); }
</style>
