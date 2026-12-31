<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref } from 'vue'
import ConsoleIcon from './ConsoleIcon.vue'

const MetricTrend = defineAsyncComponent(() => import('./MetricTrend.vue'))

interface Metric {
  id: string
  name: string
  unit: string
}

interface Dataset {
  id: string
  name: string
  scopeDimension: string
  scopeLabel: string
  scopes: string[]
  metrics: Metric[]
  defaultRange: { from: string; to: string } | null
}

interface Result {
  releaseId: number | null
  dataAsOf: string | null
  coverage: {
    status: 'READY' | 'NOT_READY' | 'STALE'
    missingDates: string[]
    staleReason: 'REFRESH_FAILED' | 'SOURCE_LAG' | 'RELEASE_PINNED' | null
  }
  totals: Record<string, string | number | null> | null
  rows: { bizDate: string; values: Record<string, string | number | null> }[]
}

const props = defineProps<{
  workspaceId: string
  canReport?: boolean
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
defineEmits<{ reports: [] }>()

const datasets = ref<Dataset[]>([])
const datasetId = ref('')
const from = ref('')
const to = ref('')
const scope = ref('')
const loading = ref(true)
const error = ref('')
const result = ref<Result | null>(null)
const trendMetricId = ref('')
const applied = ref('')
const dataset = computed(() => datasets.value.find((candidate) => candidate.id === datasetId.value))
const filterSignature = computed(() => JSON.stringify([from.value, to.value, scope.value]))
const trendMetric = computed(() => dataset.value?.metrics.find((metric) => metric.id === trendMetricId.value))
const trendPoints = computed(() => {
  if (!result.value || !trendMetric.value) return []
  const metricId = trendMetric.value.id
  return [
    ...result.value.rows.map((row) => ({
      date: row.bizDate,
      value: row.values[metricId] == null ? null : Number(row.values[metricId]),
    })),
    ...result.value.coverage.missingDates.map((date) => ({ date, value: null })),
  ].sort((a, b) => a.date.localeCompare(b.date))
})
const localTime = new Intl.DateTimeFormat('zh-CN', {
  dateStyle: 'medium',
  timeStyle: 'short',
  timeZone: 'Asia/Shanghai',
})

onMounted(loadCatalog)

async function loadCatalog() {
  loading.value = true
  error.value = ''
  try {
    datasets.value = await props.request<Dataset[]>(
      `/api/v1/metric-datasets?workspaceId=${encodeURIComponent(props.workspaceId)}`,
    )
  } catch {
    error.value = '暂时无法加载指标目录。'
  } finally {
    loading.value = false
  }
  if (datasets.value.length > 0) {
    datasetId.value = datasets.value[0].id
    await selectDataset()
  }
}

async function selectDataset() {
  scope.value = ''
  trendMetricId.value = dataset.value?.metrics[0]?.id ?? ''
  from.value = dataset.value?.defaultRange?.from ?? ''
  to.value = dataset.value?.defaultRange?.to ?? ''
  result.value = null
  error.value = ''
  if (from.value && to.value) await query()
}

function recent(days: number) {
  const end = dataset.value?.defaultRange?.to
  if (!end) return
  const start = new Date(end)
  start.setUTCDate(start.getUTCDate() - days + 1)
  from.value = start.toISOString().slice(0, 10)
  to.value = end
  error.value = ''
}

async function query() {
  const current = dataset.value
  if (!current || !from.value || !to.value) return
  const days = (Date.parse(to.value) - Date.parse(from.value)) / 86400000 + 1
  if (!Number.isInteger(days) || days < 1 || days > 90) {
    error.value = '请选择 1 至 90 天的日期范围。'
    return
  }
  loading.value = true
  error.value = ''
  result.value = null
  applied.value = filterSignature.value
  try {
    result.value = await props.request<Result>('/api/v1/metrics/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        workspaceId: props.workspaceId,
        datasetId: current.id,
        metrics: current.metrics.map((metric) => metric.id),
        dateRange: { from: from.value, to: to.value },
        groupBy: ['biz_date'],
        filters: scope.value ? { [current.scopeDimension]: [scope.value] } : {},
      }),
    })
  } catch {
    error.value = '暂时无法查询指标，请重试或联系空间管理员。'
  } finally {
    loading.value = false
  }
}

function display(metric: Metric, value?: string | number | null) {
  if (value == null) return '—'
  if (metric.unit === '分钟') return `${value} 分钟`
  return metric.unit === 'CNY' ? `¥${value}` : String(value)
}
</script>

<template>
  <section class="metric-board" aria-label="经营看板">
    <p v-if="loading && !dataset" class="notice" role="status">正在加载指标目录…</p>
    <p v-if="error" class="notice metric-notice" role="alert">
      {{ error }}
      <button v-if="!dataset" class="secondary" @click="loadCatalog">重试</button>
    </p>
    <div v-if="!loading && !error && !dataset" class="notice metric-notice">
      <p>这个工作空间尚无可查询的指标数据集。<template v-if="canReport">已接入的数据可以在「报表设计」中查看。</template></p>
      <button v-if="canReport" class="primary" @click="$emit('reports')">报表设计</button>
    </div>

    <template v-if="dataset">
      <div class="board-heading">
        <h2>{{ dataset.name }}</h2>
        <div v-if="result?.dataAsOf" class="release">
          <span>数据截至 {{ localTime.format(new Date(result.dataAsOf)) }} · 北京时间</span>
          <code>版本 {{ result.releaseId }}</code>
        </div>
      </div>
      <form class="metric-filters panel" @submit.prevent="query">
        <label v-if="datasets.length > 1">
          数据集
          <select v-model="datasetId" :disabled="loading" @change="selectDataset">
            <option v-for="entry in datasets" :key="entry.id" :value="entry.id">{{ entry.name }}</option>
          </select>
        </label>
        <label>开始日期 <input v-model="from" type="date" :max="to || undefined" required :disabled="loading"></label>
        <label>结束日期 <input v-model="to" type="date" :min="from || undefined" required :disabled="loading"></label>
        <label>
          {{ dataset.scopeLabel }}
          <select v-model="scope" :disabled="loading">
            <option value="">全部授权{{ dataset.scopeLabel }}</option>
            <option v-for="key in dataset.scopes" :key="key" :value="key">{{ dataset.scopeLabel }} {{ key }}</option>
          </select>
        </label>
        <button class="primary" type="submit" :disabled="loading">查询</button>
        <button class="secondary" type="button" :disabled="loading" @click="selectDataset">重置</button>
        <div v-if="dataset.defaultRange" class="ranges">
          <span>截至 {{ dataset.defaultRange.to }}</span>
          <button v-for="days in [7, 30]" :key="days" type="button" :disabled="loading"
            @click="recent(days)">近 {{ days }} 天</button>
        </div>
        <p v-if="result && filterSignature !== applied" class="filter-pending" role="status">
          筛选已修改，查询后更新结果。
        </p>
      </form>

      <p v-if="loading" class="notice" role="status">正在查询指标…</p>
      <p v-else-if="!dataset.defaultRange && !result && !error" class="notice">
        当前数据集尚未发布。
      </p>
      <template v-if="result">
        <p v-if="result.coverage.status === 'NOT_READY'" class="notice coverage" role="status">
          所选范围有 {{ result.coverage.missingDates.length }} 天尚无已发布数据。区间合计暂不可用。
        </p>
        <p v-else-if="result.coverage.status === 'STALE'" class="stale-note" role="status">
          <strong>{{ result.coverage.staleReason === 'RELEASE_PINNED' ? '历史版本' : '数据已过期' }}</strong>
          <span v-if="result.coverage.staleReason === 'RELEASE_PINNED'">当前使用回滚后的版本，数据更新已暂停。</span>
          <span v-else-if="result.coverage.staleReason === 'REFRESH_FAILED'">最近一次更新未成功，当前仍显示上次发布的数据。</span>
          <span v-else>源数据已超过 90 分钟未更新，以下结果截至 {{ localTime.format(new Date(result.dataAsOf!)) }}。</span>
        </p>
        <dl class="metric-summary" aria-label="区间合计">
          <div v-for="metric in dataset.metrics" :key="metric.id" class="panel" :class="{ selected: result.rows.length && trendMetricId === metric.id }">
            <dt>
              <button v-if="result.rows.length" type="button" :aria-label="'查看' + metric.name + '趋势'"
                :aria-pressed="trendMetricId === metric.id" @click="trendMetricId = metric.id">
                {{ metric.name }}<ConsoleIcon name="trend" />
              </button>
              <template v-else>{{ metric.name }}</template>
            </dt>
            <dd :class="{ negative: Number(result.totals?.[metric.id]) < 0 }">{{ display(metric, result.totals?.[metric.id]) }}</dd>
          </div>
        </dl>
        <section v-if="result.rows.length && trendMetric" class="panel trend-panel" aria-labelledby="trend-title">
          <div class="panel-heading">
            <h3 id="trend-title">按日趋势</h3>
            <label class="chart-metric">
              图表指标
              <select v-model="trendMetricId">
                <option v-for="metric in dataset.metrics" :key="metric.id" :value="metric.id">{{ metric.name }}</option>
              </select>
            </label>
          </div>
          <MetricTrend :name="trendMetric.name" :unit="trendMetric.unit" :points="trendPoints" />
        </section>
        <div v-if="result.rows.length" class="panel metric-table" tabindex="0" aria-label="按日明细表">
          <table>
            <caption>按日明细</caption>
            <thead>
              <tr><th scope="col">业务日期</th><th v-for="metric in dataset.metrics" :key="metric.id" scope="col">{{ metric.name }}</th></tr>
            </thead>
            <tbody>
              <tr v-for="row in result.rows" :key="row.bizDate">
                <th scope="row">{{ row.bizDate }}</th>
                <td v-for="metric in dataset.metrics" :key="metric.id" :class="{ negative: Number(row.values[metric.id]) < 0 }">{{ display(metric, row.values[metric.id]) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
.metric-notice, .ranges { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.ranges { margin-left: auto; min-height: 37px; color: var(--muted); font-size: 13px; }
.ranges button { border: 0; background: transparent; color: var(--accent); padding: 4px 0; }
.ranges button:hover { text-decoration: underline; }
.filter-pending { width: 100%; color: var(--accent-dark); margin: 0; }
.metric-table tbody tr:hover { background: #f6faff; }
@media(max-width:580px) {
  .metric-filters label:has(select), .ranges { grid-column: 1 / -1; }
  .ranges { width: 100%; justify-content: space-between; gap: 4px; min-height: 30px; }
}
</style>
