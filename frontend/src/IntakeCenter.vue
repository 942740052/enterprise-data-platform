<script setup lang="ts">
import { computed,onMounted,onUnmounted,ref,watch } from 'vue'
const props=defineProps<{request:<T>(url:string,init?:RequestInit)=>Promise<T>}>()
defineEmits<{close:[]}>()
interface Source {id:number,name:string,enabled:boolean}
interface Column {name:string,type:string}
interface Job {
  id:number,connectionId:number,sourceTable:string,target:string,createdAt:string,
  status:'QUEUED'|'FAILED'|'SUCCEEDED',rowCount:number|null,errorCode:string|null,mapping:Record<string,string>
}
interface Directory {connections:Source[],jobs:Job[]}
const root='/api/v1/intake'
const profile='retail-trade'
const directory=ref<Directory>({connections:[],jobs:[]})
const selected=ref(0)
const source=computed(()=>directory.value.connections.find(s=>s.id===selected.value))
const name=ref('')
const table=ref('payments')
const catalog=ref<Record<string,Column[]>>()
const fields=ref<{name:string,type:string,target:string,checked:boolean}[]>([])
const mapping=computed(()=>Object.fromEntries(fields.value.filter(c=>c.checked).map(c=>[c.name,c.target])))
const targets=computed(()=>Object.values(mapping.value))
const reserved=['oid','ctid','xmin','xmax','cmin','cmax','tableoid']
const issue=computed(()=>{
  if(!targets.value.length) return '至少选择一个字段。'
  if(targets.value.some(t=>!/^[a-z][a-z0-9_]{0,47}$/.test(t)||reserved.includes(t))) return '目标列名须以小写字母开头，最多 48 位，仅限小写字母、数字和下划线，不能使用系统字段。'
  if(new Set(targets.value).size!==targets.value.length) return '目标列名不能重复。'
  return ''
})
const busy=ref(false)
const error=ref('')
const message=ref('')
const confirm=ref<'stop'|'job'>()
const pending=computed(()=>directory.value.jobs.some(j=>j.status==='QUEUED'))
const requestKey=ref('')
const names:Record<string,string>={payments:'支付记录',refunds:'退款记录'}
const statuses={QUEUED:'等待或执行中',SUCCEEDED:'同步成功',FAILED:'同步失败'}
const errors:Record<string,string>={DISABLED:'连接已停用',ACCESS_REVOKED:'操作权限已撤销',INVALID_MAPPING:'字段不匹配',CONNECTION_FAILED:'连接异常',COPY_FAILED:'写入暂存表失败'}
const time=(v:string)=>new Date(v).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
function reset(){
  confirm.value=undefined
  message.value=''
  error.value=''
  requestKey.value=''
}
function columns(){
  fields.value=(catalog.value?.[table.value]??[]).map(c=>({...c,target:c.name,checked:true}))
  reset()
}
watch(table,columns)
watch(selected,()=>{catalog.value=undefined;columns();name.value=''}, {flush:'sync'})
const post=<T,>(path:string,body:unknown)=>props.request<T>(root+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
let generation=0
async function refresh(){
  const ticket=++generation
  try{
    const data=await props.request<Directory>(root)
    if(ticket!==generation)return
    directory.value=data
    if(source.value && !source.value.enabled){catalog.value=undefined;confirm.value=undefined}
  }catch{
    if(ticket===generation)error.value='连接与任务列表读取失败，请刷新。'
  }
}
async function act(action:'test'|'register'|'toggle'|'create'){
  if(busy.value)return
  busy.value=true
  generation++
  error.value=message.value=''
  confirm.value=undefined
  try{
    if(action==='test'){
      catalog.value=undefined
      catalog.value=await post<Record<string,Column[]>>('/test',{profile})
      columns()
      message.value='连接正常，已验证两张业务表的读取权限。'
    }else if(action==='register'){
      const saved=await post<Source>('/connections',{name:name.value.trim(),profile})
      const previous=catalog.value
      directory.value.connections.unshift(saved)
      selected.value=saved.id
      catalog.value=previous
      columns()
      message.value='连接已登记，请选择源表并配置映射。'
    }else if(action==='toggle' && source.value){
      const saved=await post<Source>('/enabled',{connectionId:selected.value,enabled:!source.value.enabled})
      source.value.enabled=saved.enabled
      catalog.value=undefined
      columns()
      message.value=saved.enabled?'已启用，请重新测试连接。':'连接已停用。'
    }else if(action==='create'){
      requestKey.value ||= crypto.randomUUID()
      const job=await post<{id:number}>('/jobs',{connectionId:selected.value,sourceTable:table.value,mapping:mapping.value,requestKey:requestKey.value})
      requestKey.value=''
      message.value='已提交任务 #'+job.id+'，请查看下方同步记录。'
      await refresh()
    }
  }catch(e){
    const code=e instanceof Error?e.message:''
    error.value=code==='HTTP 409'?'连接名称重复或连接状态已变化，请刷新检查。':code==='HTTP 502'?'连接测试失败，请核对服务端只读凭据和表结构。':code==='HTTP 403'?'无接入管理权限。':'操作失败，请检查输入并重试。'
  }finally{busy.value=false}
}
let timer:number
onMounted(()=>{
  void refresh()
  timer=window.setInterval(()=>{if(!document.hidden && !busy.value && pending.value) void refresh()},2500)
})
onUnmounted(()=>{generation++;window.clearInterval(timer)})
</script>

<template>
  <section aria-label="数据源接入" class="intake">
    <header><h1>数据源接入</h1><button class="secondary" :disabled="busy" @click="$emit('close')">返回数据源管理</button></header>
    <p class="intro">零售经营 · 使用只读凭据提取全量快照，写入独立暂存区。现有看板和发布版本不受影响。</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <p v-if="message" role="status">{{ message }}</p>
    <fieldset :disabled="busy" class="layout">
      <section class="panel">
        <h2><i>1</i>连接配置</h2>
        <label>已登记连接<select v-model="selected"><option :value="0">＋ 登记新连接</option>
          <option v-for="s in directory.connections" :key="s.id" :value="s.id">{{ s.name }}{{ s.enabled?'':'（已停用）' }}</option>
        </select></label>
        <label v-if="!selected">连接名称<input v-model="name" maxlength="50" placeholder="例如 零售交易库" @input="reset"></label>
        <div class="profile">
          <strong>PostgreSQL</strong><code>retail_source / trade</code>
          <small>只读凭据 · retail-trade</small>
        </div>
        <header>
          <button v-if="!source||source.enabled" class="primary" @click="act('test')">测试连接</button>
          <button v-if="!source" class="secondary" :disabled="!catalog||!name.trim()" @click="act('register')">登记连接</button>
          <button v-else class="secondary" @click="source.enabled?confirm='stop':act('toggle')">{{ source.enabled?'停用连接':'启用连接' }}</button>
        </header>
        <div v-if="confirm==='stop'" class="confirm">
          <p>停用「{{ source?.name }}」后，无法新建同步，尚未开始的任务会失败。已开始的同步和历史快照保留。</p>
          <header><button class="secondary" @click="confirm=undefined">取消</button><button class="primary" @click="act('toggle')">确认停用</button></header>
        </div>
      </section>
      <section class="panel">
        <header><h2><i>2</i>选择源表</h2><small>全量快照 · 单次执行</small></header>
        <template v-if="catalog">
          <div class="tables">
            <button v-for="(cols,t) in catalog" :key="t" :aria-pressed="table===t" @click="table=String(t)">
              <strong>{{ names[t] }}</strong><small>{{ t }} · {{ cols.length }} 个字段</small>
            </button>
          </div>
          <header><h2><i>3</i>字段映射</h2><small>已选 {{ targets.length }} / {{ fields.length }}</small></header>
          <div class="field heading"><span>源字段</span><span>字段类型</span><span>暂存区列名</span></div>
          <div v-for="f in fields" :key="f.name" class="field">
            <label><input type="checkbox" v-model="f.checked" @change="reset">{{ f.name }}</label>
            <code>{{ f.type }}</code>
            <input :aria-label="f.name+' 目标列'" v-model="f.target" maxlength="48" :disabled="!f.checked" @input="reset">
          </div>
          <p v-if="issue" role="alert">{{ issue }}</p>
          <header class="bottom"><small>{{ selected?'目标 · intake_stage 独立快照表':'请先登记连接，再创建同步任务。' }}</small>
            <button class="primary" :disabled="!!issue||!source?.enabled" @click="confirm='job'">创建同步任务</button>
          </header>
          <div class="confirm" v-if="confirm==='job'">
            <p>从「{{ source?.name }}」全量同步 trade.{{ table }} 的 {{ targets.length }} 个字段，立即执行一次。</p>
            <header><button class="secondary" @click="confirm=undefined">取消</button><button class="primary" @click="act('create')">确认执行</button></header>
          </div>
        </template>
        <p v-else class="empty">{{ source&&!source.enabled?'连接已停用。':'测试连接后显示可读取的表和字段。' }}</p>
      </section>
    </fieldset>
    <section class="panel jobs">
      <header><h2>同步记录</h2><small>最近 30 次 · 北京时间</small><button class="secondary" :disabled="busy" @click="error='';refresh()">刷新记录</button></header>
      <p v-if="!directory.jobs.length">尚未创建接入任务。</p>
      <details v-for="j in directory.jobs" :key="j.id">
        <summary>#{{ j.id }} · {{ directory.connections.find(s=>s.id===j.connectionId)?.name }} / {{ j.sourceTable }}
          <b :class="j.status">{{ statuses[j.status] }} {{ j.rowCount!==null?j.rowCount+' 行':'' }}</b>
          <small>{{ time(j.createdAt) }}</small>
        </summary>
        <p v-if="j.errorCode">{{ errors[j.errorCode]??j.errorCode }}</p>
        <code v-if="j.status==='SUCCEEDED'">{{ j.target }}</code>
        <p v-for="(target,field) in j.mapping" :key="field">{{ field }} → {{ target }}</p>
      </details>
    </section>
  </section>
</template>

<style scoped>
.intake{font-size:14px;container-type:inline-size}
header,h2,.field label{display:flex;align-items:center;flex-wrap:wrap;gap:10px}
h1,h2{margin-right:auto}
h1{font-size:30px}
h2{font-size:18px}
i{background:var(--accent-pale);color:var(--accent-dark);border-radius:50%;width:26px;text-align:center;font-size:15px;font-style:normal}
.layout{padding:0;margin:18px 0;border:0;min-width:0;display:grid;grid-template-columns:minmax(265px,30%) minmax(0,1fr);align-items:start;gap:18px}
.panel{padding:20px;min-width:0}
label{display:grid;gap:6px;margin:16px 0}
input:not([type=checkbox]),select{font:inherit;min-width:0;width:100%;border:1px solid var(--border);padding:8px;border-radius:7px;background:white;color:inherit}
input[type=checkbox]{accent-color:var(--accent);margin:0}
input:disabled{opacity:.45}
.profile,.confirm,.empty,p[role]{padding:14px;border-radius:9px;background:#f0f7f5;margin:14px 0;color:var(--accent-dark)}
.profile{display:grid;gap:6px}
small,code,.heading{font-size:13px;color:var(--muted)}
.tables{display:flex;gap:10px;margin:16px 0 24px}
.tables button{flex:1;color:inherit;text-align:left;border:1px solid var(--border);border-radius:10px;background:white;padding:12px;display:grid;gap:4px}
.tables button[aria-pressed=true]{background:var(--accent-pale);color:var(--accent-dark);border-color:var(--accent)}
.field{display:grid;grid-template-columns:1.25fr 1fr 1.3fr;align-items:center;border-bottom:1px solid var(--border);gap:8px;padding:6px 0;overflow-wrap:anywhere}
.field label{margin:0}
.heading,.bottom{margin-top:14px}
.bottom,.confirm header{justify-content:space-between}
.confirm header{margin-top:10px}
p[role=alert],.FAILED{color:#a53b1b}
.jobs p,.jobs code{margin-top:8px;overflow-wrap:anywhere}
details{border-top:1px solid var(--border);margin-top:12px;padding-top:12px;overflow-wrap:anywhere}
summary{cursor:pointer}
summary b,summary small{margin-left:16px}
.SUCCEEDED{color:var(--accent)}
@container(max-width:800px){.layout{grid-template-columns:minmax(0,1fr)}.panel{padding:14px}}
@container(max-width:520px){.field{grid-template-columns:minmax(0,1fr) minmax(0,1fr);font-size:12px}.field code,.field.heading span:nth-child(2){display:none}.tables button{padding:8px}summary small{display:block;margin:6px 0}}
</style>
