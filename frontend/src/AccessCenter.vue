<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

type Permission = 'MEMBER' | 'OPERATE' | 'RELEASE' | 'ADMIN' | 'SCOPE'
interface Person { id: number, name: string, serviceAccount: boolean }
interface Right { permission: Permission, dataset?: string | null, scopeKey?: string | null }
interface Audit extends Right {
  revision: number, actor: string, target: string, granted: boolean, reason: string, occurredAt: string
}
interface Directory {
  revision: number
  actorId: number
  people: Person[]
  scopes: { dataset: string, label: string, scopeKey: string }[]
  grants: (Right & { principalId: number })[]
  history: Audit[]
}
const props = defineProps<{
  spaces: { slug: string, name: string }[]
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
const workspace = ref(props.spaces[0].slug)
const url = computed(() => '/api/v1/access?workspaceId=' + encodeURIComponent(workspace.value))
const info = ref<Directory>()
const selected = ref<number>()
const person = computed(() => info.value?.people.find(p => p.id === selected.value))
const grants = computed(() => info.value?.grants.filter(g => g.principalId === selected.value) ?? [])
const loading = ref(false)
const message = ref('')
const error = ref('')
const dialog = ref<HTMLDialogElement>()
const pending = ref<{ right: Right, granted: boolean }>()
const intakeChange = computed(() => workspace.value === 'retail' && !person.value?.serviceAccount &&
  ((pending.value?.right.permission === 'ADMIN' && has({ permission: 'RELEASE' })) ||
   (pending.value?.right.permission === 'RELEASE' && has({ permission: 'ADMIN' }))))
const reason = ref('')
const saving = ref(false)
const labels = { MEMBER: '空间成员', OPERATE: '批次运维', RELEASE: '发布管理', ADMIN: '权限管理', SCOPE: '数据范围' }
const descriptions = {
  MEMBER: '进入工作空间，数据范围另行授权',
  OPERATE: '查看运行总览、数据源、血缘和质量报告',
  RELEASE: '回滚与恢复发布，申请或复核补数',
  ADMIN: '管理其他成员权限并查看授权记录',
}
const roles: Right[] = [{ permission: 'MEMBER' }, { permission: 'OPERATE' }, { permission: 'RELEASE' }, { permission: 'ADMIN' }]
const scopes = computed<Right[]>(() => info.value?.scopes.map(s => ({
  permission: 'SCOPE', dataset: s.dataset, scopeKey: s.scopeKey,
})) ?? [])
function title(r: Right) {
  if (r.permission !== 'SCOPE') return labels[r.permission]
  const scope = info.value?.scopes.find(s => s.dataset === r.dataset && s.scopeKey === r.scopeKey)
  return (scope?.label ?? '范围') + ' ' + r.scopeKey + ' · ' + r.dataset
}
function has(r: Right) {
  return grants.value.some(g => g.permission === r.permission && (r.permission !== 'SCOPE' ||
    (g.dataset === r.dataset && g.scopeKey === r.scopeKey)))
}
function lock(r: Right) {
  if (selected.value === info.value?.actorId) return '本人只读'
  if (r.permission === 'MEMBER') return grants.value.length > 1 ? '先撤回其他权限' : ''
  if (!has({ permission: 'MEMBER' })) return '需先加入空间'
  if (r.permission === 'SCOPE') return ''
  if (person.value?.serviceAccount && !has(r)) return '服务账号受限'
  if (r.permission === 'OPERATE' && has({ permission: 'RELEASE' })) return '先撤回发布管理'
  if (r.permission === 'RELEASE' && !has({ permission: 'OPERATE' })) return '需先授予批次运维'
  return ''
}
async function load(reset = true) {
  if (reset) { selected.value = undefined; message.value = '' }
  loading.value = true
  info.value = undefined
  error.value = ''
  try {
    const result = await props.request<Directory>(url.value)
    info.value = result
    selected.value = result.people.find(p => p.id === selected.value)?.id ??
      result.people.find(p => !p.serviceAccount && p.id !== result.actorId)?.id ?? result.people[0]?.id
  } catch {
    error.value = '无法读取权限，请检查当前授权并刷新。'
  } finally { loading.value = false }
}
function preview(right: Right) {
  if (lock(right)) return
  pending.value = { right, granted: !has(right) }
  reason.value = ''
  message.value = ''
  dialog.value?.showModal()
}
async function submit() {
  const change = pending.value
  if (!change || !info.value || !reason.value.trim() || saving.value) return
  saving.value = true
  try {
    await props.request(url.value, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...change.right, targetId: selected.value, granted: change.granted,
        revision: info.value.revision, reason: reason.value.trim() }) })
    message.value = person.value?.name + ' · ' + title(change.right) + (change.granted ? ' 已授予' : ' 已撤回')
  } catch (e) {
    message.value = e instanceof Error && e.message === 'HTTP 409' ? '权限状态已变化，请重新核对。' : '未能确认变更结果，请核对授权记录。'
  } finally {
    dialog.value?.close()
    await load(false)
    saving.value = false
  }
}
onMounted(() => load())
</script>

<template>
  <section aria-label="用户权限">
    <header>
      <h1>用户权限</h1>
      <select v-model="workspace" aria-label="管理工作空间" :disabled="loading || saving" @change="load()">
        <option v-for="s in spaces" :key="s.slug" :value="s.slug">{{ s.name }}</option>
      </select>
      <button class="secondary" :disabled="loading || saving" @click="load(false)">刷新</button>
    </header>
    <p v-if="message" class="notice" role="status">{{ message }}</p>
    <p v-if="loading" class="notice" role="status">正在读取权限…</p>
    <p v-else-if="error" class="notice" role="alert">{{ error }}</p>
    <template v-if="info">
      <div class="layout">
        <nav class="panel" aria-label="账号列表">
          <h2>空间账号 · {{ info.people.length }}</h2>
          <button v-for="p in info.people" :key="p.id" :aria-pressed="selected === p.id" @click="selected = p.id; message = ''">
            <strong>{{ p.name }}</strong>
            <small>{{ p.serviceAccount ? '服务账号' : p.id === info.actorId ? '当前账号' : '用户' }} ·
              {{ info.grants.some(g => g.principalId === p.id && g.permission === 'MEMBER') ? '已加入' : '未加入' }}</small>
          </button>
        </nav>
        <article v-if="person" class="panel">
          <header><h2>{{ person.name }}</h2><small>授权版本 {{ info.revision }}</small></header>
          <template v-for="group in [roles, scopes]" :key="group === roles ? 'roles' : 'scopes'">
            <h3>{{ group === roles ? '空间权限' : '数据范围' }}</h3>
            <div v-for="r in group" :key="title(r)" class="row">
              <div><strong>{{ title(r) }}</strong>
                <small v-if="r.permission !== 'SCOPE'">{{ descriptions[r.permission] }}</small>
              </div>
              <span :class="{ yes: has(r) }">{{ has(r) ? '已授权' : '未授权' }}</span>
              <small v-if="lock(r)">{{ lock(r) }}</small>
              <button v-else class="secondary" :aria-label="(has(r) ? '撤回' : '授予') + title(r)" @click="preview(r)">{{ has(r) ? '撤回' : '授予' }}</button>
            </div>
          </template>
        </article>
      </div>
      <section class="panel audit" aria-label="授权记录">
        <h2>授权记录 <small>最近 30 条 · 北京时间</small></h2>
        <p v-if="!info.history.length">暂无权限变更记录。</p>
        <div v-for="item in info.history" :key="item.revision" class="event">
          <strong>{{ item.actor }} → {{ item.target }} · {{ item.granted ? '授予' : '撤回' }}{{ title(item) }}</strong>
          <small>#{{ item.revision }} · {{ new Date(item.occurredAt).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai' }) }}</small>
          <p>{{ item.reason }}</p>
        </div>
      </section>
      <dialog ref="dialog" aria-label="确认权限变更" @cancel="saving && $event.preventDefault()">
        <form v-if="pending && person" @submit.prevent="submit">
          <h2>确认权限变更</h2>
          <p>{{ spaces.find(s => s.slug === workspace)?.name }} · {{ person.name }}</p>
          <strong>{{ title(pending.right) }} · {{ pending.granted ? '未授权 → 已授权' : '已授权 → 未授权' }}</strong>
          <p>保存后从下一次请求生效。变更原因和操作人将记入授权记录。</p>
          <p v-if="intakeChange" class="access-warning">{{ pending.granted
            ? '该成员将同时拥有权限管理和发布管理权限，可导入数据并对所有接入快照进行整表统计，不受指标数据范围限制。'
            : '该成员将失去数据接入与报表权限，其负责的同步计划将暂停。' }}</p>
          <label>变更原因<textarea v-model="reason" rows="3" maxlength="500" required :disabled="saving"></textarea></label>
          <header>
            <button type="button" class="secondary" :disabled="saving" @click="dialog?.close()">取消</button>
            <button type="submit" class="primary" :disabled="saving || !reason.trim()">确认{{ pending.granted ? '授予' : '撤回' }}</button>
          </header>
        </form>
      </dialog>
    </template>
  </section>
</template>

<style scoped>
.access-warning { background:#fff4de; color:#80460d; padding:12px; border-radius:8px; }
section { display: grid; gap: 16px; font-size: 14px; overflow-wrap: anywhere; }
header { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
h1 { font-size: 30px; }
h1, h2 { margin-right: auto; }
h2 { font-size: 18px; }
h3 { margin: 20px 0 6px; color: var(--accent-dark); font-size: 14px; }
.layout { display: grid; grid-template-columns: minmax(210px, 26%) minmax(0, 1fr); align-items: start; gap: 16px; }
.panel { padding: 20px; }
nav { display: grid; gap: 7px; }
nav button { background: none; border: 0; color: inherit; padding: 12px; text-align: left; border-radius: 8px; overflow-wrap: anywhere; }
nav button:hover { background: #f4f8f6; }
nav button[aria-pressed=true] { background: var(--accent-pale); box-shadow: inset 3px 0 var(--accent); color: var(--accent-dark); }
small { color: var(--muted); font-size: 12px; font-weight: 400; }
strong + small { display: block; margin-top: 4px; }
.row { display: grid; grid-template-columns: 1fr 65px 110px; align-items: center; gap: 10px; border-top: 1px solid var(--border); padding: 12px 0; }
.row > :last-child { justify-self: end; }
.row span { color: var(--muted); font-size: 13px; }
.row .yes { color: var(--accent); font-weight: 650; }
.event { border-top: 1px solid var(--border); padding-top: 12px; }
.event p, .audit > p { color: var(--muted); margin-top: 5px; }
dialog { border: 0; border-radius: 14px; padding: 24px; color: inherit; width: min(440px,94vw); }
dialog::backdrop { background: #132d286b; }
form { display: grid; gap: 14px; }
form header { justify-content: end; }
select, textarea { font: inherit; border: 1px solid #b2c8c0; padding: 8px; border-radius: 8px; background: white; color: inherit; }
textarea { display: block; width: 100%; margin-top: 5px; }
@media (max-width: 900px) { .layout { grid-template-columns: minmax(0,1fr); } nav { grid-template-columns: repeat(2,minmax(0,1fr)); } nav h2 { grid-column: 1/-1; } }
@media (max-width: 530px) { .panel { padding: 14px; } .row { grid-template-columns: 1fr 46px 76px; gap: 6px; } h1 { font-size: 24px; } }
</style>
