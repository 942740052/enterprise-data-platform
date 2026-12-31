<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

interface Member { id: number, name: string, serviceAccount: boolean, granted: boolean }
interface Directory { revision: number, people: Member[] }
const props = defineProps<{
  report: { id: number, name: string, revision: number }
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
const emit = defineEmits<{ close: [], denied: [] }>()

const dialog = ref<HTMLDialogElement>()
const members = ref<Member[]>([])
const targetId = ref<number>()
const member = computed(() => members.value.find(person => person.id === targetId.value))
const granted = computed(() => members.value.filter(person => person.granted))
const reason = ref('')
const busy = ref(false)
const error = ref('')
const message = ref('')
const stale = ref(false)
const endpoint = '/api/v1/reports/' + props.report.id + '/shares'

function clear() {
  reason.value = error.value = message.value = ''
}

async function sync(change = false) {
  const recipient = member.value
  if (busy.value || stale.value || (change && (!recipient || !reason.value.trim()))) return
  busy.value = true
  error.value = message.value = ''
  try {
    const payload = change && recipient ? {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        targetId: recipient.id, granted: !recipient.granted,
        revision: props.report.revision, reason: reason.value.trim(),
      }),
    } : undefined
    const updated = await props.request<Directory>(endpoint, payload)
    if (updated.revision !== props.report.revision) throw new Error('HTTP 409')
    members.value = updated.people
    if (change && recipient) {
      message.value = recipient.granted ? '已撤回对「' + recipient.name + '」的共享。' : '已共享给「' + recipient.name + '」。'
    }
    if (!member.value) targetId.value = undefined
    reason.value = ''
  } catch (e) {
    const code = e instanceof Error ? e.message : ''
    if (code === 'HTTP 403') {
      dialog.value?.close()
      emit('denied')
      return
    }
    if (code === 'HTTP 400') {
      error.value = '请核对成员及变更原因。'
      return
    }
    members.value = []
    stale.value = code === 'HTTP 409' || code === 'HTTP 404'
    error.value = stale.value ? '报表或共享权限已发生变化。请关闭此窗口，刷新列表并重新打开报表。'
      : '无法确认当前共享状态，请重新读取成员列表。'
  } finally {
    busy.value = false
  }
}
onMounted(() => { dialog.value?.showModal(); void sync() })
</script>

<template>
  <dialog ref="dialog" aria-labelledby="share-title" @close="emit('close')" @cancel="busy && $event.preventDefault()">
    <form @submit.prevent="sync(true)">
      <header>
        <h2 id="share-title">管理共享</h2>
        <span>版本 {{ report.revision }}</span>
      </header>
      <strong>{{ report.name }}</strong>
      <p class="warning">接收成员可查看本版本的完整统计结果，不受门店数据范围限制。请确认分组和指标可对其公开。保存更改或归档后，共享自动失效。</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="!members.length && busy" role="status">正在读取空间成员…</p>
      <p v-else-if="!members.length && !error">暂时没有其他成员，请先在「用户权限」中添加空间成员。</p>
      <template v-if="members.length">
        <div v-if="granted.length" class="recipients">
          <span>已共享 · {{ granted.length }}</span>
          <button v-for="person in granted" :key="person.id" type="button" :disabled="busy"
            @click="targetId = person.id; clear()">{{ person.name }}</button>
        </div>
        <label>接收成员
          <select v-model="targetId" required :disabled="busy" @change="clear">
            <option disabled :value="undefined">选择一位成员</option>
            <option v-for="person in members" :key="person.id" :value="person.id">
              {{ person.name }}{{ person.serviceAccount ? ' · 服务账号' : '' }}{{ person.granted ? ' · 已共享' : '' }}
            </option>
          </select>
        </label>
        <label>变更原因
          <textarea v-model="reason" required rows="2" maxlength="500" placeholder="写明业务用途，原因将记入审计记录"
            :disabled="busy || !member" @input="message = error = ''"></textarea>
        </label>
      </template>
      <p v-if="message" role="status">{{ message }}</p>
      <footer>
        <button type="button" class="secondary" :disabled="busy" @click="dialog?.close()">关闭</button>
        <button v-if="members.length" type="submit" class="primary" :class="{ withdraw: member?.granted }"
          :disabled="busy || !member || !reason.trim()">{{ busy ? '提交中…' : member?.granted ? '确认撤回' : '确认共享' }}</button>
        <button v-else-if="error && !stale" type="button" class="primary" :disabled="busy" @click="sync()">重新读取</button>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
dialog { width: min(500px, 93vw); border: 0; border-radius: 16px; color: var(--ink); padding: clamp(16px, 4vw, 24px); }
dialog::backdrop { background: #14243d70; }
form, label { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; }
header, footer, .recipients { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
header { justify-content: space-between; }
footer { justify-content: flex-end; margin-top: 4px; }
strong, p, button { overflow-wrap: anywhere; }
span, p, label { font-size: 13px; }
span { color: var(--muted); }
.warning { background: #fff4e3; color: #80460d; padding: 12px; border-radius: 9px; }
.recipients { max-height: 92px; overflow: auto; }
.recipients button { font-size: 13px; border: none; background: var(--accent-pale); color: var(--accent-dark); padding: 5px 10px; border-radius: 7px; }
.recipients button:hover { text-decoration: underline; }
label { gap: 6px; font-weight: 550; }
textarea, select { border: 1px solid var(--border); border-radius: 8px; padding: 9px; width: 100%; font-weight: 400; background: var(--paper); }
textarea { resize: vertical; }
[role=status] { color: #126254; }
[role=alert] { color: #a53828; }
.withdraw { background: #ab392f; border-color: #ab392f; }
</style>
