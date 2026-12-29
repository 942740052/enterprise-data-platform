<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'

interface Release {
  datasetId: string
  releaseId: number
  batchId: number
  activeReleaseId: number
  revision: number
  resumeReleaseId: number | null
  coveredFrom: string
  coveredTo: string
  dataAsOf: string
  finishedAt: string
  projectDigest: string
}
interface Operation {
  operationId: string
  datasetId: string
  action: 'ROLLBACK' | 'RESUME'
  actorName: string
  expectedReleaseId: number
  targetReleaseId: number
  reason: string
  status: 'PENDING' | 'SUCCEEDED' | 'FAILED'
  errorCode: string | null
  createdAt: string
}
interface Backfill {
  id: string
  datasetId: string
  expectedReleaseId: number
  dateFrom: string
  dateTo: string
  reason: string
  requesterName: string
  reviewerName: string | null
  createdAt: string
  status: 'SUBMITTED' | 'APPROVED' | 'REJECTED' | 'SUCCEEDED' | 'FAILED'
  canReview: boolean
  batchId: number | null
  errorCode: string | null
}
interface Page {
  releases: Release[]
  nextBefore: number | null
}
const props = defineProps<{
  workspaceId: string
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
defineEmits<{ quality: [batchId: number] }>()

const releases = ref<Release[]>([])
const nextBefore = ref<number | null>(null)
const operations = ref<Operation[]>([])
const backfills = ref<Backfill[]>([])
const repairing = ref(false)
const dateFrom = ref('')
const dateTo = ref('')
const reviewError = ref('')
const repairStatuses = { SUBMITTED: '待复核', APPROVED: '已批准，等待结果', REJECTED: '已驳回', SUCCEEDED: '补数完成', FAILED: '补数失败' }
const selected = ref<Release | null>(null)
const dialog = ref<HTMLDialogElement>()
const reason = ref('')
const loading = ref(false)
const submitting = ref(false)
const failed = ref(false)
const submitError = ref('')
const statuses = { PENDING: '等待执行', SUCCEEDED: '已完成', FAILED: '执行失败' }
const errors: Record<string, string> = {
  OUTSIDE_RANGE: '覆盖日期或申请范围外的数据有变化，请核对源数据和申请日期。',
  INTERRUPTED: '执行中断，核对批次后可重新申请。',
  VERSION_CONFLICT: '当前版本已变化，请刷新后重新核对。',
  RELEASE_UNAVAILABLE: '版本缺少有效的质量报告。',
  INTEGRITY_FAILED: '历史版本内容与发布摘要不符，请检查数仓。',
  ACCESS_REVOKED: '执行前权限已撤回。',
  RECEIPT_MISMATCH: '操作记录与执行回执不一致，请联系管理员。',
}
const format = new Intl.DateTimeFormat('zh-CN', {
  dateStyle: 'medium', timeStyle: 'medium', timeZone: 'Asia/Shanghai',
})
let key = ''
let timer: number | undefined
let disposed = false

async function load(append = false) {
  if (loading.value || disposed) return
  window.clearTimeout(timer)
  loading.value = true
  failed.value = false
  const workspace = new URLSearchParams({ workspaceId: props.workspaceId })
  const params = new URLSearchParams(workspace)
  if (append && nextBefore.value !== null) params.set('before', String(nextBefore.value))
  try {
    // A completed operation implies its warehouse transaction has already committed.
    const history = await props.request<Operation[]>(`/api/v1/operations?${workspace}`)
    backfills.value = await props.request<Backfill[]>(`/api/v1/backfills?${workspace}`)
    const page = await props.request<Page>(`/api/v1/releases?${params}`)
    releases.value = append ? releases.value.concat(page.releases) : page.releases
    nextBefore.value = page.nextBefore
    operations.value = history
    if (!disposed && (history.some(row => row.status === 'PENDING') ||
      backfills.value.some(row => row.status === 'APPROVED' || row.status === 'SUBMITTED'))) {
      timer = window.setTimeout(() => load(), 2000)
    }
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}

async function review(item: Backfill, decision: 'approve' | 'reject') {
  if (submitting.value) return
  submitting.value = true
  reviewError.value = ''
  try {
    await props.request(`/api/v1/backfills/${item.id}/${decision}?workspaceId=${encodeURIComponent(props.workspaceId)}`, { method: 'POST' })
    await load()
  } catch {
    reviewError.value = '未能确认复核结果，请刷新查看最新状态。'
  } finally {
    submitting.value = false
  }
}

function open(row: Release, backfill = false) {
  repairing.value = backfill
  dateFrom.value = row.coveredFrom
  dateTo.value = row.coveredTo
  selected.value = row
  submitError.value = ''
  reason.value = ''
  key = crypto.randomUUID()
  dialog.value?.showModal()
}

async function submit() {
  const row = selected.value
  if (!row || !reason.value.trim() || submitting.value || loading.value) return
  window.clearTimeout(timer)
  const action = repairing.value ? 'backfills' : row.resumeReleaseId === null ? 'rollback' : 'resume'
  submitting.value = true
  submitError.value = ''
  try {
    await props.request<Operation>(`/api/v1/datasets/${encodeURIComponent(row.datasetId)}/${action}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
      body: JSON.stringify({
        workspaceId: props.workspaceId, expectedReleaseId: row.activeReleaseId,
        expectedRevision: row.revision, reason: reason.value.trim(),
        ...(repairing.value ? { dateFrom: dateFrom.value, dateTo: dateTo.value } : { targetReleaseId: row.releaseId }),
      }),
    })
    dialog.value?.close()
    await load()
  } catch (error) {
    submitError.value = error instanceof Error && error.message === 'HTTP 409'
      ? '版本或请求内容已变化。请取消并刷新页面，再核对目标版本。'
      : '未能确认操作结果，请重试或刷新后查看操作记录。'
  } finally {
    submitting.value = false
  }
}

onMounted(() => load())
onUnmounted(() => { disposed = true; window.clearTimeout(timer) })
</script>

<template>
  <section class="releases" aria-label="发布管理">
    <div class="board-heading">
      <h2>发布版本</h2>
      <button type="button" class="secondary" :disabled="loading || submitting" @click="load()">刷新</button>
    </div>
    <p v-if="failed" class="notice" role="alert">暂时无法读取发布记录，请刷新重试。</p>
    <p v-else-if="loading && !releases.length" class="notice" role="status">正在加载发布记录…</p>
    <p v-else-if="!releases.length" class="notice">暂无通过质量检查的发布版本。</p>
    <ol v-if="releases.length" class="panel versions" aria-label="可核验版本">
      <li v-for="row in releases" :key="row.releaseId">
        <div>
          <strong>版本 {{ row.releaseId }}</strong>
          <span v-if="row.releaseId === row.activeReleaseId" class="tag" :class="{ pinned: row.resumeReleaseId !== null }">
            {{ row.resumeReleaseId === null ? '当前生效' : '已回滚 · 更新暂停' }}
          </span>
          <span v-else-if="row.releaseId === row.resumeReleaseId" class="tag">回滚前版本</span>
          <code>{{ row.datasetId }}</code>
        </div>
        <div>
          <span>覆盖 {{ row.coveredFrom }} 至 {{ row.coveredTo }}</span>
          <small>数据截至 {{ format.format(new Date(row.dataAsOf)) }}</small>
        </div>
        <div>
          <button class="link" type="button" @click="$emit('quality', row.batchId)">批次 #{{ row.batchId }} 质量报告</button>
          <small>最近发布 {{ format.format(new Date(row.finishedAt)) }}</small>
        </div>
        <div>
          <button v-if="row.releaseId === row.activeReleaseId && row.resumeReleaseId === null"
            class="secondary" type="button" :disabled="failed || submitting || loading"
            @click="open(row, true)">申请补数</button>
          <button v-if="row.releaseId !== row.activeReleaseId && (row.resumeReleaseId === null || row.resumeReleaseId === row.releaseId)"
            type="button" class="secondary"
            :disabled="failed || loading || submitting || operations.some(op => op.datasetId === row.datasetId && op.status === 'PENDING')"
            @click="open(row)">{{ row.resumeReleaseId === null ? '回滚到此版本' : '恢复发布' }}</button>
        </div>
      </li>
    </ol>
    <button v-if="nextBefore !== null" type="button" class="secondary run-more" :disabled="loading" @click="load(true)">
      加载更多版本
    </button>
    <h3>补数申请</h3>
    <p v-if="reviewError" role="alert" class="run-diagnostic">{{ reviewError }}</p>
    <p v-if="!backfills.length && !loading && !failed" class="notice">暂无补数申请。提交后需另一位发布管理员复核。</p>
    <ol v-if="backfills.length" class="panel history" aria-label="补数记录">
      <li v-for="item in backfills" :key="item.id">
        <div class="panel-heading">
          <strong>{{ item.datasetId }} · 版本 {{ item.expectedReleaseId }} · {{ item.dateFrom }} 至 {{ item.dateTo }}</strong>
          <span class="run-status" :data-status="item.status">{{ repairStatuses[item.status] }}</span>
        </div>
        <p>{{ item.reason }}</p>
        <small>{{ item.requesterName }} 申请 · {{ format.format(new Date(item.createdAt)) }}
          <template v-if="item.reviewerName"> · {{ item.reviewerName }} 复核</template>
        </small>
        <p v-if="item.batchId">批次 #{{ item.batchId }}</p>
        <p v-if="item.errorCode" class="run-diagnostic">{{ errors[item.errorCode] ?? item.errorCode }}</p>
        <div v-if="item.canReview" class="actions">
          <button class="secondary" :disabled="submitting || loading || failed" @click="review(item, 'reject')">驳回</button>
          <button class="primary" :disabled="submitting || loading || failed" @click="review(item, 'approve')">批准补数</button>
        </div>
      </li>
    </ol>
    <h3>最近操作</h3>
    <p v-if="!operations.length && !loading && !failed" class="notice">还没有回滚或恢复操作。</p>
    <ol v-else-if="operations.length" class="panel history" aria-label="操作记录" aria-live="polite">
      <li v-for="op in operations" :key="op.operationId">
        <div class="panel-heading">
          <strong>{{ op.action === 'ROLLBACK' ? '回滚' : '恢复发布' }} · 版本 {{ op.expectedReleaseId }} → {{ op.targetReleaseId }}</strong>
          <span class="run-status" :data-status="op.status">{{ statuses[op.status] }}</span>
        </div>
        <p>{{ op.reason }}</p>
        <small>{{ op.actorName }} · {{ op.datasetId }} · {{ format.format(new Date(op.createdAt)) }}</small>
        <p v-if="op.errorCode" class="run-diagnostic">{{ errors[op.errorCode] ?? '执行失败，请核对操作记录。' }}</p>
      </li>
    </ol>
    <dialog ref="dialog" aria-labelledby="confirm-title" @cancel="submitting && $event.preventDefault()">
      <form v-if="selected" @submit.prevent="submit">
        <template v-if="repairing">
          <h2 id="confirm-title">申请补数</h2>
          <strong>{{ selected.datasetId }} · 版本 {{ selected.activeReleaseId }}</strong>
          <p>复核通过后将读取最新来源并重算。若覆盖日期或所选日期外的指标变化，本次补数不会发布。</p>
          <label>开始日期<input v-model="dateFrom" type="date" :min="selected.coveredFrom" :max="selected.coveredTo" required></label>
          <label>结束日期<input v-model="dateTo" type="date" :min="dateFrom" :max="selected.coveredTo" required></label>
        </template>
        <template v-else>
        <h2 id="confirm-title">{{ selected.resumeReleaseId === null ? '确认回滚' : '确认恢复发布' }}</h2>
        <strong>{{ selected.datasetId }} · 版本 {{ selected.activeReleaseId }} → {{ selected.releaseId }}</strong>
        <p>目标版本覆盖 {{ selected.coveredFrom }} 至 {{ selected.coveredTo }}<br>
          数据截至 {{ format.format(new Date(selected.dataAsOf)) }}</p>
        <p>{{ selected.resumeReleaseId === null
          ? '所有使用此数据集的看板和接口将切换到历史版本。定时和手动更新会暂停，直到恢复发布。'
          : '将切回回滚前的版本，并允许后续批次继续更新。' }}</p>
        </template>
        <label>操作原因
          <textarea v-model="reason" required maxlength="500" rows="3" :disabled="submitting" placeholder="填写问题现象或关联工单号"></textarea>
        </label>
        <p v-if="submitError" class="run-diagnostic" role="alert">{{ submitError }}</p>
        <div class="actions">
          <button class="secondary" type="button" :disabled="submitting" @click="dialog?.close()">取消</button>
          <button class="primary" type="submit" :disabled="submitting || loading || !reason.trim()">提交操作</button>
        </div>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.releases, form { display: grid; gap: 14px; }
ol { margin: 0; padding: 0; list-style: none; overflow-wrap: anywhere; font-size: 14px; }
li { padding: 16px 20px; }
li + li { border-top: 1px solid var(--border); }
.versions li { display: grid; align-items: center; gap: 14px; grid-template-columns: 1fr 1.25fr 1.1fr 130px; }
.versions li > div:last-child { text-align: right; }
small, code { display: block; font-size: 13px; color: var(--muted); margin-top: 4px; }
.tag { display: inline-block; margin-left: 8px; border-radius: 6px; padding: 2px 7px; color: var(--accent-dark); background: var(--accent-pale); font-size: 12px; }
.pinned { color: #784225; background: #fff2e5; }
.link { color: var(--accent-dark); border: 0; padding: 0; background: transparent; }
.link:hover { text-decoration: underline; }
h3 { margin-top: 10px; }
.history p { margin-top: 5px; }
dialog { width: min(440px, 94vw); border: 0; border-radius: 16px; color: inherit; padding: 24px; }
dialog::backdrop { background: #132d286b; }
dialog p { color: var(--muted); font-size: 14px; }
label { display: grid; gap: 6px; font-size: 14px; }
input, textarea { font: inherit; resize: vertical; border: 1px solid #b2c8c0; border-radius: 8px; padding: 10px; min-width: 0; }
.actions { display: flex; gap: 10px; justify-content: end; }
@media (max-width: 1150px) {
  .versions li { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 560px) {
  .versions li { grid-template-columns: minmax(0, 1fr); gap: 9px; }
  .versions li > div:last-child { text-align: left; }
  .versions li > div:last-child:empty { display: none; }
}
</style>
