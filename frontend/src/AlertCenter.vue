<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref } from 'vue'
import ConsoleIcon from './ConsoleIcon.vue'

const props = defineProps<{
  spaces: { slug: string, name: string, canManageAccess: boolean, canManageReleases: boolean }[]
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
const kinds = {
  PIPELINE_FAILED: { title: '数据更新失败', reference: '批次', advice: '在批次运维中核对失败阶段和质量报告。下一次更新成功后自动恢复。' },
  INTAKE_FAILED: { title: '接入同步失败', reference: '同步任务', advice: '在数据源接入中检查连接、字段和计划授权，使用同一来源和计划重新同步。' },
  INTAKE_STALLED: { title: '同步超过 15 分钟', reference: '同步任务', advice: '检查接入执行进程、任务队列和数据源响应时间。排队和执行时间合并计算。' },
  RELEASE_PINNED: { title: '发布已暂停', reference: '版本', advice: '当前使用指定的历史版本。请先核对回滚原因，再由发布管理员恢复发布。' },
  SOURCE_LAG: { title: '源数据已过期', reference: '版本', advice: '最新发布数据的源时间已落后超过 90 分钟。核对上游数据的完整性和截至时间。' },
}
const deliveries = { SKIPPED: '仅站内', PENDING: '等待投递', SENT: '已投递', FAILED: '投递失败' }
const statuses = { ALL: '全部', OPEN: '待确认', ACKNOWLEDGED: '已确认', RESOLVED: '已恢复' }
type Status = keyof typeof statuses
type Delivery = keyof typeof deliveries
type Incident = {
  id: number, kind: keyof typeof kinds, label: string, referenceId: number, diagnosticCode: string | null,
  dataAsOf: string | null, openedAt: string, acknowledgedAt: string | null, acknowledgedBy: string | null,
  note: string | null, resolvedAt: string | null, openingDelivery: Delivery, recoveryDelivery: Delivery | null
}
interface Page {
  totals: { openCount: number, acknowledgedCount: number, resolvedCount: number }
  incidents: Incident[]
  nextBefore: number | null
  webhookEnabled: boolean
  pipelineScanAt: string | null
  intakeScanAt: string | null
  serverTime: string
}
const space = ref(props.spaces[0]?.slug ?? '')
const workspace = computed(() => props.spaces.find(w => w.slug === space.value))
const canIntake = computed(() => space.value === 'retail' && workspace.value?.canManageAccess && workspace.value.canManageReleases)
const state = ref<Status>('ALL')
const page = ref<Page>()
const cursors = ref<number[]>([])
const selected = ref<Incident>()
const comment = ref('')
const busy = ref(false)
const loading = ref(false)
const problem = ref('')
const formError = ref('')
const dialog = ref<HTMLDialogElement>()
const confirmation = ref('')
const filters = computed(() => {
  const t = page.value?.totals
  return [
    { value: 'ALL', count: t && t.openCount + t.acknowledgedCount + t.resolvedCount, icon: 'alerts' },
    { value: 'OPEN', count: t?.openCount, icon: 'warning' },
    { value: 'ACKNOWLEDGED', count: t?.acknowledgedCount, icon: 'clock' },
    { value: 'RESOLVED', count: t?.resolvedCount, icon: 'ok' },
  ] as const
})
const scans = computed(() => {
  const result = [{ label: '指标巡检', time: page.value?.pipelineScanAt }]
  if (canIntake.value) result.push({ label: '接入巡检', time: page.value?.intakeScanAt })
  return result
})
const scanLag = computed(() => page.value && scans.value.some(s => !s.time || Date.parse(page.value!.serverTime) - Date.parse(s.time) > 45000))
const format = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium', timeZone: 'Asia/Shanghai', hourCycle: 'h23' })
const time = (v: string) => format.format(new Date(v))
const advice = (item: Incident) => item.kind === 'INTAKE_FAILED' && item.label.endsWith(' / CSV')
  ? '核对 CSV 文件内容和格式。由原上传人使用相同名称重新上传，成功后自动恢复。'
  : kinds[item.kind].advice
const endState = (item: Incident) => item.resolvedAt ? 'RESOLVED' : item.acknowledgedAt ? 'ACKNOWLEDGED' : 'OPEN'
let timer: number
let controller: AbortController | undefined
async function load(reset = false) {
  controller?.abort()
  if (!space.value) return
  if (reset) {
    page.value = undefined
    confirmation.value = ''
  }
  const current = new AbortController()
  controller = current
  loading.value = true
  problem.value = ''
  const params = new URLSearchParams({ workspaceId: space.value, status: state.value })
  const before = cursors.value.at(-1)
  if (before) params.set('before', String(before))
  try {
    const response = await props.request<Page>('/api/v1/alerts?' + params, { signal: current.signal })
    if (!current.signal.aborted) page.value = response
  } catch (error) {
    if (current.signal.aborted) return
    page.value = undefined
    problem.value = error instanceof Error && error.message === 'HTTP 403'
      ? '当前账号无此空间的告警查看权限。' : '告警记录暂时不可用，请稍后刷新。'
  } finally {
    if (!current.signal.aborted) loading.value = false
  }
}
function filter(status: Status) {
  state.value = status
  cursors.value = []
  void load(true)
}
function paginate(before?: number) {
  if (before) cursors.value.push(before)
  else cursors.value.pop()
  void load(true)
}
async function open(incident: Incident) {
  selected.value = incident
  confirmation.value = comment.value = formError.value = ''
  await nextTick()
  dialog.value?.showModal()
}
async function acknowledge() {
  if (!selected.value || busy.value || !comment.value.trim()) return
  busy.value = true
  const id = selected.value.id
  const params = new URLSearchParams({ workspaceId: space.value })
  try {
    await props.request('/api/v1/alerts/' + id + '/acknowledge?' + params, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ note: comment.value.trim() }),
    })
    dialog.value?.close()
    confirmation.value = '已确认告警 #' + id + '。系统将继续跟踪，异常消失后自动标记恢复。'
    await load()
  } catch (error) {
    const status = error instanceof Error ? error.message : ''
    if (['HTTP 403', 'HTTP 404', 'HTTP 409'].includes(status)) {
      dialog.value?.close()
      await load()
      if (!problem.value) problem.value = '权限或告警状态已变化，未覆盖已有记录。请核对最新状态。'
    } else {
      formError.value = '未能确认提交结果，请原样重试或刷新查看记录。'
    }
  } finally {
    busy.value = false
  }
}
function refreshVisible() {
  if (!document.hidden && !loading.value && !busy.value && !dialog.value?.open) void load()
}
onMounted(() => {
  void load()
  timer = window.setInterval(refreshVisible, 15000)
  document.addEventListener('visibilitychange', refreshVisible)
})
onUnmounted(() => {
  controller?.abort()
  window.clearInterval(timer)
  document.removeEventListener('visibilitychange', refreshVisible)
})
</script>

<template>
  <section class="alerts" aria-label="告警中心">
    <header>
      <div>
        <h1>告警中心</h1>
        <p class="intro">查看数据异常、记录处理进度并追踪恢复情况。</p>
      </div>
      <div class="tools">
        <select v-model="space" aria-label="告警工作空间" @change="filter('ALL')">
          <option v-for="w in spaces" :key="w.slug" :value="w.slug">{{ w.name }}</option>
        </select>
        <button class="secondary" :disabled="loading" @click="load()"><ConsoleIcon name="refresh" />刷新</button>
      </div>
    </header>
    <div class="filters" role="group" aria-label="按告警状态筛选">
      <button v-for="item in filters" :key="item.value" :aria-pressed="state === item.value" :class="['panel', item.value]"
        @click="filter(item.value)">
        <span class="symbol"><ConsoleIcon :name="item.icon" /></span>
        <span>{{ statuses[item.value] }}</span>
        <strong>{{ item.count ?? '—' }}</strong>
      </button>
    </div>
    <p v-if="problem" class="notice" role="alert">{{ problem }}</p>
    <p v-if="confirmation" class="notice" role="status">{{ confirmation }}</p>
    <p v-if="!page && loading" class="notice" role="status">正在读取告警…</p>
    <template v-if="page">
      <p v-if="scanLag" role="alert" class="notice">巡检尚未完成或延迟超过 45 秒。以下状态可能已过期，请检查监控服务。</p>
      <section class="panel records" aria-label="告警记录">
        <header>
          <h2>告警记录</h2>
          <span class="channel"><ConsoleIcon name="alerts" />{{ page.webhookEnabled ? '站内与 Webhook' : '站内通知' }}</span>
        </header>
        <div v-if="!page.incidents.length" class="empty">
          <ConsoleIcon name="ok" />
          <p>{{ state === 'ALL' ? '当前没有告警记录' : '没有符合筛选条件的告警' }}</p>
          <button v-if="state !== 'ALL'" class="secondary" @click="filter('ALL')">查看全部</button>
        </div>
        <article v-for="incident in page.incidents" :key="incident.id" :class="endState(incident)" :aria-label="incident.label">
          <div class="identity">
            <span class="symbol"><ConsoleIcon :name="endState(incident) === 'RESOLVED' ? 'ok' : 'warning'" /></span>
            <div>
              <h3>{{ kinds[incident.kind].title }}</h3>
              <p>{{ incident.label }}</p>
            </div>
          </div>
          <div class="ref">
            <strong>{{ kinds[incident.kind].reference }} #{{ incident.referenceId }}</strong>
            <small v-if="incident.dataAsOf">数据截至 {{ time(incident.dataAsOf) }}</small>
            <small v-else-if="incident.diagnosticCode">{{ incident.diagnosticCode }}</small>
          </div>
          <div class="stamp">
            <b>{{ statuses[endState(incident)] }}</b>
            <small>发现于 {{ time(incident.openedAt) }}</small>
          </div>
          <button v-if="endState(incident) === 'OPEN'" class="secondary" @click="open(incident)">确认告警</button>
          <details>
            <summary>处置详情 · #{{ incident.id }} <span v-if="incident.openingDelivery === 'FAILED' || incident.recoveryDelivery === 'FAILED'" class="danger">通知投递失败</span></summary>
            <div class="detail">
              <p>{{ advice(incident) }}</p>
              <ol>
                <li>发现异常 · {{ time(incident.openedAt) }} · {{ deliveries[incident.openingDelivery] }}</li>
                <li v-if="incident.acknowledgedAt">{{ incident.acknowledgedBy }} 已确认 · {{ time(incident.acknowledgedAt) }}
                  <p class="note">{{ incident.note }}</p>
                </li>
                <li v-if="incident.resolvedAt">自动恢复 · {{ time(incident.resolvedAt) }}
                  <span v-if="incident.recoveryDelivery"> · {{ deliveries[incident.recoveryDelivery] }}</span>
                </li>
              </ol>
            </div>
          </details>
        </article>
        <footer>
          <span v-for="scan in scans" :key="scan.label">{{ scan.label }} {{ scan.time ? time(scan.time) : '等待中' }}</span>
          <span>北京时间 · 每 15 秒刷新</span>
          <div v-if="cursors.length || page.nextBefore" class="tools">
            <button class="secondary" :disabled="!cursors.length" @click="paginate()">上一页</button>
            <button class="secondary" :disabled="!page.nextBefore" @click="paginate(page.nextBefore ?? undefined)">下一页</button>
          </div>
        </footer>
      </section>
    </template>
    <dialog ref="dialog" aria-labelledby="alert-heading" @cancel="busy && $event.preventDefault()">
      <form v-if="selected" @submit.prevent="acknowledge">
        <h2 id="alert-heading">确认告警 #{{ selected.id }}</h2>
        <strong>{{ selected.label }} · {{ kinds[selected.kind].title }}</strong>
        <p>{{ advice(selected) }}</p>
        <label>处理说明<textarea v-model="comment" required maxlength="280" rows="4" :disabled="busy" autofocus
          placeholder="填写已采取的措施或关联工单号"></textarea></label>
        <small>确认后仍会继续巡检。请勿填写密钥、客户资料或业务明细。</small>
        <p v-if="formError" class="danger" role="alert">{{ formError }}</p>
        <div class="tools">
          <button class="secondary" type="button" :disabled="busy" @click="dialog?.close()">取消</button>
          <button class="primary" type="submit" :disabled="busy || !comment.trim()">确认提交</button>
        </div>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.alerts { display: grid; gap: 18px; container-type: inline-size; font-size: 14px; color: var(--ink); overflow-wrap: anywhere; }
header, .tools, .identity, .channel, footer, button { display: flex; align-items: center; gap: 10px; }
header, footer { flex-wrap: wrap; justify-content: space-between; }
.tools { flex-wrap: wrap; }
h1 { font-size: 29px; }
h2 { font-size: 18px; }
h3 { font-size: 15px; }
p, small, footer, summary, .channel { color: var(--muted); }
small, footer, .channel { font-size: 12px; }
select, textarea { border: 1px solid var(--border); background: var(--paper); color: var(--ink); border-radius: 8px; padding: 8px 12px; max-width: 100%; }
.filters { display: grid; grid-template-columns: repeat(4,minmax(0,1fr)); gap: 12px; }
.filters button { padding: 16px; color: var(--muted); transition: border-color .16s, background .16s; }
.filters button:hover { border-color: var(--accent); }
.filters button[aria-pressed=true] { border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); }
.filters strong { margin-left: auto; color: var(--ink); font-size: 22px; font-variant-numeric: tabular-nums; }
.ALL { --tone: var(--accent); --soft: var(--accent-pale); }
.OPEN { --tone: #af4915; --soft: #fff3e5; }
.ACKNOWLEDGED { --tone: #465bc1; --soft: #eef1ff; }
.RESOLVED { --tone: #097859; --soft: #e4f7f1; }
.symbol { display: grid; place-items: center; flex: 0 0 34px; height: 34px; background: var(--soft); color: var(--tone); border-radius: 9px; }
.records header, article, footer { padding: 17px 22px; }
article, footer { border-top: 1px solid var(--border); }
article { display: grid; align-items: start; grid-template-columns: 1.45fr 1fr 1fr 92px; gap: 10px 20px; }
.identity { align-items: start; gap: 13px; }
.identity p, small { display: block; margin-top: 4px; }
.stamp b { display: inline-block; background: var(--soft); color: var(--tone); border-radius: 6px; padding: 2px 8px; font-size: 12px; }
article button { justify-self: end; color: var(--accent-dark); }
details { grid-column: 1 / -1; padding-left: 47px; }
summary { cursor: pointer; font-size: 13px; width: fit-content; }
summary:hover { color: var(--accent); }
.detail { padding: 14px 18px; border-radius: 10px; margin-top: 10px; background: var(--accent-pale); }
ol { padding-left: 18px; margin: 10px 0 0; font-size: 13px; }
li + li { margin-top: 5px; }
.note { white-space: pre-wrap; }
.empty { text-align: center; margin: 48px auto 64px; }
.empty svg { color: #097859; width: 32px; height: 32px; }
.empty button { margin: 14px auto 0; }
footer { justify-content: start; gap: 5px 16px; }
footer .tools { margin-left: auto; }
footer button { font-size: 12px; }
dialog { width: min(460px,94vw); border: 0; padding: 24px; border-radius: 16px; color: inherit; }
dialog::backdrop { background: #0d213c63; }
form { display: grid; gap: 14px; }
label { display: grid; gap: 6px; min-width: 0; }
textarea { resize: vertical; min-width: 0; width: 100%; }
dialog .tools { justify-content: end; }
.danger { color: #ad381a; }
@container (max-width: 870px) {
  .filters { grid-template-columns: repeat(2,minmax(0,1fr)); }
  article { grid-template-columns: minmax(0,1.3fr) 1fr auto; }
  .identity { grid-column: 1 / 3; grid-row: 1; }
  article button { grid-area: 1 / 3; }
  .ref { grid-column: 1; }
  .stamp { grid-column: 2 / 4; }
  details { padding-left: 0; }
}
@container (max-width: 510px) {
  .filters { gap: 8px; }
  .filters button { gap: 6px; font-size: 13px; padding: 10px; }
  .filters strong { font-size: 18px; }
  .symbol { flex-basis: 24px; height: 24px; border-radius: 6px; }
  .symbol svg { width: 15px; height: 15px; }
  .records header, article, footer { padding: 14px; }
  article { grid-template-columns: minmax(0,1fr) auto; gap: 9px; }
  .identity { grid-column: 1 / -1; gap: 9px; }
  article button { grid-area: 3 / 2; }
  .ref { grid-column: 1 / -1; }
  .stamp { grid-column: 1; }
  .tools { width: 100%; }
  .tools select { min-width: 0; flex: 1; }
}
</style>
