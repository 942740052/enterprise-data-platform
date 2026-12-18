<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

type Outcome = 'PASS' | 'FAIL' | 'SKIPPED' | 'ERROR'
interface Check {
  ruleCode: string
  ruleName: string
  guidance: string
  outcome: Outcome
  failures: number | null
}
interface Batch {
  batchId: number
  datasetId: string
  runStatus: 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'INTERRUPTED'
  releaseId: number | null
  projectDigest: string
  checkedAt: string
  checks: Check[]
}
interface Page {
  batches: Batch[]
  nextBefore: number | null
}

const props = defineProps<{
  workspaceId: string
  batchId: number | null
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
defineEmits<{ all: [] }>()

const names: Record<Outcome, string> = { PASS: '通过', FAIL: '未通过', SKIPPED: '未执行', ERROR: '检查异常' }
const time = new Intl.DateTimeFormat('zh-CN', {
  month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Shanghai',
})
const fullTime = new Intl.DateTimeFormat('zh-CN', {
  dateStyle: 'medium', timeStyle: 'medium', timeZone: 'Asia/Shanghai',
})
const batches = ref<Batch[]>([])
const selected = ref<Batch | null>(null)
const onlyIssues = ref(false)
const loading = ref(false)
const failed = ref(false)
const nextBefore = ref<number | null>(null)
const passed = computed(() => selected.value?.checks.filter(check => check.outcome === 'PASS').length ?? 0)

function hasIssues(batch: Batch) {
  return batch.checks.some(check => check.outcome !== 'PASS')
}

async function load(append = false) {
  if (loading.value) return
  loading.value = true
  failed.value = false
  const params = new URLSearchParams({
    workspaceId: props.workspaceId, onlyIssues: String(onlyIssues.value), limit: '10',
  })
  if (props.batchId !== null) params.set('batchId', String(props.batchId))
  if (append && nextBefore.value !== null) params.set('before', String(nextBefore.value))
  if (!append) {
    batches.value = []
    selected.value = null
    nextBefore.value = null
  }
  try {
    const page = await props.request<Page>(`/api/v1/quality/results?${params}`)
    batches.value.push(...page.batches)
    if (!append) selected.value = page.batches[0] ?? null
    nextBefore.value = page.nextBefore
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

onMounted(() => load())
</script>

<template>
  <section class="quality" aria-labelledby="quality-title">
    <div class="board-heading">
      <h2 id="quality-title">质量报告</h2>
      <label v-if="batchId === null" class="issue-toggle">
        <input v-model="onlyIssues" type="checkbox" :disabled="loading" @change="load()" />
        仅看异常
      </label>
      <button v-else type="button" class="secondary" @click="$emit('all')">查看全部报告</button>
      <button class="secondary" type="button" :disabled="loading" @click="load()">刷新</button>
    </div>
    <p v-if="failed" class="notice" role="alert">暂时无法读取质量报告，请刷新重试。</p>
    <p v-if="loading" role="status">正在加载质量报告…</p>
    <p v-else-if="!failed && !selected" class="notice">
      {{ onlyIssues ? '没有发现异常检查。' : '暂无质量报告。批次完成规则检查后，结果会显示在这里。' }}
    </p>
    <div v-if="selected" class="quality-layout" :class="{ single: batchId !== null }">
      <div v-if="batchId === null" class="compact-selector">
        <label class="chart-metric">检查批次
          <select v-model="selected" :disabled="loading">
            <option v-for="batch in batches" :key="batch.batchId" :value="batch">
              #{{ batch.batchId }} · {{ batch.datasetId }} · {{ hasIssues(batch) ? '有异常' : '全部通过' }}
            </option>
          </select>
        </label>
        <button v-if="nextBefore !== null" type="button" class="secondary" :disabled="loading" @click="load(true)">加载更早的报告</button>
      </div>
      <nav v-if="batchId === null" class="quality-history panel" aria-label="检查批次">
        <button v-for="batch in batches" :key="batch.batchId" type="button"
          :aria-pressed="batch.batchId === selected.batchId" @click="selected = batch">
          <strong>#{{ batch.batchId }}</strong>
          <span :class="hasIssues(batch) ? 'issue' : 'passed'">{{ hasIssues(batch) ? '有异常' : '全部通过' }}</span>
          <code>{{ batch.datasetId }}</code>
          <time :datetime="batch.checkedAt">{{ time.format(new Date(batch.checkedAt)) }}</time>
        </button>
        <button v-if="nextBefore !== null" class="more" type="button" :disabled="loading" @click="load(true)">
          加载更早的报告
        </button>
      </nav>
      <article class="panel quality-report" aria-label="规则检查结果" aria-live="polite">
        <header>
          <div>
            <h3>批次 #{{ selected.batchId }} <code>{{ selected.datasetId }}</code></h3>
            <p>{{ fullTime.format(new Date(selected.checkedAt)) }} 检查
              <span v-if="selected.releaseId !== null"> · 已发布版本 {{ selected.releaseId }}</span>
              <span v-else> · {{ selected.runStatus === 'RUNNING' ? '处理中' : '未发布' }}</span>
            </p>
          </div>
          <strong :class="hasIssues(selected) ? 'issue' : 'passed'">{{ passed }} / {{ selected.checks.length }} 项通过</strong>
        </header>
        <div class="quality-progress" aria-hidden="true">
          <span v-for="check in selected.checks" :key="check.ruleCode" :data-outcome="check.outcome"></span>
        </div>
        <ul>
          <li v-for="check in selected.checks" :key="check.ruleCode" :data-outcome="check.outcome">
            <strong>{{ check.ruleName }}</strong>
            <span class="outcome">{{ names[check.outcome] }}<template v-if="check.outcome === 'FAIL'"> · {{ check.failures }} 条</template></span>
            <p v-if="check.outcome === 'SKIPPED'">上游检查或建模未完成，暂时没有该项结果。</p>
            <p v-else-if="check.outcome === 'ERROR'">检查未正常完成，请核对批次日志和规则配置。</p>
            <p v-else>{{ check.guidance }}</p>
          </li>
        </ul>
        <footer>项目版本 <code :title="selected.projectDigest">{{ selected.projectDigest.slice(0, 12) }}</code></footer>
      </article>
    </div>
  </section>
</template>

<style scoped>
.quality { display: grid; gap: 14px; }
.board-heading h2 { margin-right: auto; }
.issue-toggle { display: flex; align-items: center; gap: 7px; font-size: 14px; color: var(--muted); cursor: pointer; }
.issue-toggle input { margin: 0; accent-color: var(--accent); width: 16px; height: 16px; }
.quality-layout { display: grid; grid-template-columns: minmax(235px, 26%) minmax(0, 1fr); gap: 16px; align-items: start; }
.quality-layout.single { grid-template-columns: minmax(0, 1fr); }
.compact-selector { display: none; }
.quality-history { display: grid; padding: 6px; max-height: 550px; overflow: auto; gap: 3px; }
.quality-history button {
  display: grid; grid-template-columns: 1fr auto; align-items: center; gap: 5px 8px; padding: 12px;
  background: transparent; border: 0; border-radius: 9px; text-align: left; font-size: 14px; color: inherit;
}
.quality-history button:hover { background: #f3f8f5; }
.quality-history button[aria-pressed="true"] { background: var(--accent-pale); box-shadow: inset 3px 0 var(--accent); }
.quality-history span { justify-self: end; font-size: 12px; font-weight: 650; }
.quality-history button.more { display: block; color: var(--accent-dark); text-align: center; }
code, time, footer { color: var(--muted); font-size: 12px; font-weight: 400; overflow-wrap: anywhere; }
.quality-report { padding: 20px 22px; }
.quality-report header, h3 { display: flex; align-items: center; flex-wrap: wrap; gap: 7px 12px; }
.quality-report header { justify-content: space-between; }
.quality-report header strong { font-variant-numeric: tabular-nums; }
.quality-report header p { margin-top: 3px; }
.quality-report p { font-size: 13px; color: var(--muted); }
.passed { color: var(--accent-dark); }
.issue { color: #993d2e; }
.quality-progress { display: flex; gap: 5px; margin: 15px 0 5px; }
.quality-progress span { flex: 1; height: 5px; border-radius: 6px; background: var(--bar); }
[data-outcome="PASS"] { --bar: var(--accent); --ink: var(--accent-dark); --tint: var(--accent-pale); }
[data-outcome="FAIL"], [data-outcome="ERROR"] { --bar: #c25338; --ink: #943c25; --tint: #fff0e7; }
[data-outcome="SKIPPED"] { --bar: #cad5d2; --ink: #536861; --tint: #edf2f1; }
ul { list-style: none; padding: 0; margin: 0; }
li { display: grid; align-items: center; grid-template-columns: 1fr auto; gap: 5px 12px; border-bottom: 1px solid var(--border); padding: 15px 0; }
li strong { font-size: 15px; }
li p { grid-column: 1 / -1; }
.outcome { padding: 3px 9px; border-radius: 7px; color: var(--ink); background: var(--tint); font-size: 13px; font-weight: 600; }
footer { padding-top: 12px; }
@media (max-width: 920px) {
  .quality-layout { grid-template-columns: minmax(0, 1fr); gap: 10px; }
  .quality-history { display: none; }
  .compact-selector { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
  .compact-selector label { flex: auto; min-width: 0; }
  .compact-selector select { flex: 1; }
  .quality-report { padding: 16px; }
}
</style>
