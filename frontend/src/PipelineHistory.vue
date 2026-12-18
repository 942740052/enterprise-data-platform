<script setup lang="ts">
import { onMounted, ref } from 'vue'

type Status = 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'INTERRUPTED'

interface Run {
  batchId: number
  datasetId: string
  scheduledFor: string | null
  attempt: number
  status: Status
  phase: 'extract' | 'build' | 'publish'
  startedAt: string
  finishedAt: string | null
  releaseId: number | null
  diagnosticCode: string | null
  syncMode: 'snapshot' | 'incremental' | 'partition_snapshot' | null
  inputRows: number | null
  lowerRevision: string | null
  upperRevision: string | null
  hasQualityResults: boolean
}

interface Page {
  runs: Run[]
  nextBefore: number | null
}

const props = defineProps<{
  workspaceId: string
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
defineEmits<{ quality: [batchId: number] }>()

const statuses: Record<Status, string> = {
  RUNNING: '运行中', SUCCEEDED: '成功', FAILED: '失败', INTERRUPTED: '中断',
}
const phases: Record<Run['phase'], string> = { extract: '接入', build: '建模与校验', publish: '发布' }
const syncModes = { snapshot: '全量快照', incremental: '增量同步', partition_snapshot: '分区快照' }
const diagnostics: Record<string, string> = {
  SOURCE_CURSOR_INVALID: '源标识已变更或位点异常。请先核对来源，确认后重新建立全量基线。',
  SOURCE_FEED_GAP: '变更日志不连续。请恢复缺失记录，或核对来源后重新建立全量基线。',
  ARCHIVE_CHECKSUM: '原始批次归档校验失败。请检查对象存储中的文件完整性。',
  SOURCE_MANIFEST_INVALID: '文件清单不符合约定。先检查版本、日期与分区。',
  SOURCE_FILE_CHECKSUM: 'CSV 摘要与清单不一致。核对文件内容与 SHA-256。',
  SOURCE_FILE_ROW_COUNT: '文件行数与清单不一致。核对导出内容和清单行数。',
  SOURCE_FILE_SIZE: '源文件超过单对象大小限制，需调整分区导出。',
  SOURCE_SCHEMA_INVALID: '字段或时间格式不符合源数据约定。',
  SOURCE_COVERAGE_INVALID: '源记录或模型结果超出了声明的数据覆盖范围。',
  DBT_TEST_FAILED: 'dbt 数据质量规则未通过。上一发布版本仍可查询。',
  QUALITY_EVIDENCE_INVALID: '必检规则缺失或结果异常。核对项目规则配置和本次检查结果。',
  BUILD_TIMEOUT: '建模或校验超时。核对作业日志和源数据规模。',
  EXTRACT_FAILED: '读取或校验源数据时失败。检查数据源连接及作业日志。',
  BUILD_FAILED: '建模或校验失败。检查 dbt 作业日志。',
  PUBLISH_FAILED: '发布失败。检查数仓事务与作业日志。',
  INTEGRITY_FAILED: '已有版本的内容与原发布摘要不符。请核查数仓和归档。',
  WORKER_INTERRUPTED: '前一次任务进程中断，调度器已发现未结束的批次。',
}

const runs = ref<Run[]>([])
const status = ref<Status | ''>('')
const nextBefore = ref<number | null>(null)
const loading = ref(false)
const failed = ref(false)
const clock = new Intl.DateTimeFormat('zh-CN', {
  dateStyle: 'medium', timeStyle: 'medium', timeZone: 'Asia/Shanghai',
})

function time(value: string) {
  return clock.format(new Date(value))
}

async function load(before?: number) {
  if (loading.value) return
  const params = new URLSearchParams({ workspaceId: props.workspaceId })
  if (status.value) params.set('status', status.value)
  if (before !== undefined) params.set('before', String(before))
  loading.value = true
  failed.value = false
  if (before === undefined) {
    runs.value = []
    nextBefore.value = null
  }
  try {
    const page = await props.request<Page>(`/api/v1/pipeline-runs?${params}`)
    runs.value.push(...page.runs)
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
  <section class="pipeline-history" aria-labelledby="pipeline-heading">
    <div class="board-heading">
      <h2 id="pipeline-heading">批次历史</h2>
      <label class="chart-metric run-filter">
        运行状态
        <select v-model="status" :disabled="loading" @change="load()">
          <option value="">全部状态</option>
          <option v-for="(label, value) in statuses" :key="value" :value="value">{{ label }}</option>
        </select>
      </label>
      <button type="button" class="secondary" :disabled="loading" @click="load()">刷新</button>
    </div>

    <p v-if="failed" class="notice" role="alert">暂时无法读取批次历史，请刷新重试。</p>
    <p v-if="loading" class="notice" role="status">正在加载批次…</p>
    <p v-else-if="!failed && !runs.length" class="notice">当前筛选条件下没有批次。</p>
    <ol v-if="runs.length" class="run-list" aria-label="批次列表">
      <li v-for="run in runs" :key="run.batchId" class="panel run-entry">
        <div class="panel-heading">
          <h3>批次 #{{ run.batchId }} <code>{{ run.datasetId }}</code></h3>
          <span class="run-status" :data-status="run.status">{{ statuses[run.status] }}</span>
        </div>
        <dl>
          <div><dt>阶段</dt><dd>{{ phases[run.phase] }}</dd></div>
          <div><dt>触发</dt><dd>{{ run.scheduledFor ? `定时 · ${time(run.scheduledFor)}` : '手动' }}</dd></div>
          <div><dt>开始时间</dt><dd>{{ time(run.startedAt) }}</dd></div>
          <div><dt>结束时间</dt><dd>{{ run.finishedAt ? time(run.finishedAt) : '—' }}</dd></div>
          <div><dt>尝试次数</dt><dd>{{ run.attempt }}</dd></div>
          <div><dt>发布版本</dt><dd>{{ run.releaseId ?? '—' }}</dd></div>
        </dl>
        <div v-if="run.syncMode" class="run-sync">
          <strong>{{ syncModes[run.syncMode] }}</strong>
          <span>{{ run.syncMode === 'incremental' ? '变更' : '读取' }} {{ run.inputRows?.toLocaleString('zh-CN') }} 条</span>
          <span v-if="run.upperRevision !== null">入仓位点
            <template v-if="run.lowerRevision !== null">{{ run.lowerRevision }} → </template>{{ run.upperRevision }}
          </span>
          <button v-if="run.hasQualityResults" type="button" class="run-quality" @click="$emit('quality', run.batchId)">
            查看质量报告 <span aria-hidden="true">→</span>
          </button>
        </div>
        <p v-if="run.diagnosticCode" class="run-diagnostic">
          {{ diagnostics[run.diagnosticCode] ?? '检查此批次的作业日志。' }}
        </p>
      </li>
    </ol>
    <button v-if="nextBefore !== null" type="button" class="secondary run-more" :disabled="loading"
      @click="load(nextBefore)">加载更早的批次</button>
  </section>
</template>
