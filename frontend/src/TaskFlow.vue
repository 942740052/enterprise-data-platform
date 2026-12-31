<script setup lang="ts">
import { computed, onMounted, ref, watch, onUnmounted } from 'vue'
import type { Overview, Page, Source } from './operations'
import FlowEditor from './FlowEditor.vue'

const props = defineProps<{
  spaces: { slug: string, name: string, canManageReleases: boolean, canManageAccess: boolean }[]
  request: <T>(path: string, init?: RequestInit) => Promise<T>
}>()
defineEmits<{ inspect: [slug: string, panel: 'quality' | 'runs', batch: number], intake: [] }>()
const canIntake = computed(() => props.spaces.some(w => w.slug === 'retail' && w.canManageReleases && w.canManageAccess))
const phases = ['extract','build','publish']
const titles = ['数据接入','清洗与校验','版本发布']
const labels = { SUCCEEDED:'成功', FAILED:'失败', INTERRUPTED:'中断', RUNNING:'运行中', WAIT:'等待上游', BLOCKED:'已阻塞' }
const outcomes = { PASS:'通过', FAIL:'未通过', ERROR:'异常', SKIPPED:'未执行' }
type Check = { ruleName:string, outcome:keyof typeof outcomes }
const sources = ref<Source[]>([])
const key = (s:Source) => s.dataset.workspaceId + '/' + s.dataset.datasetId
const pick = ref('')
const current = computed(()=>sources.value.find(s=>key(s)===pick.value))
const editing = ref(false)
const editable = computed(()=>props.spaces.some(w=>w.slug===current.value?.dataset.workspaceId && w.canManageReleases))
const runs = ref<Page['runs']>([])
const batch = ref<number>()
const run = computed(()=>runs.value.find(r=>r.batchId===batch.value))
const active = ref(1)
const loading = ref(false)
const error = ref(false)
const checks = ref<Check[]>([])
const checking = ref(false)
const kinds = { MIN_ROWS:'输入行数 ≥',MAX_ROWS:'输入行数 ≤',MIN_DAYS:'覆盖天数 ≥',SQL_MIN:'SQL 结果 ≥',SQL_MAX:'SQL 结果 ≤',EXTRACT:'接入',BUILD:'构建' }
interface FlowEvent {
  atTime:string, revision:number, nodeName:string, kind:keyof typeof kinds,
  actual:number|null, threshold:number|null, passed:boolean
}
const events=ref<FlowEvent[]>([])
const logState=ref('')
watch(run,async (r,_,cleanup)=>{
  events.value=[]
  if(!r||!current.value) return
  let valid=true
  cleanup(()=>{valid=false})
  logState.value='正在加载节点记录…'
  try{
    const params=new URLSearchParams({workspaceId:current.value.dataset.workspaceId,batchId:String(r.batchId)})
    const list=await props.request<FlowEvent[]>('/api/v1/flow/events?'+params)
    if(valid){
      events.value=list
      logState.value=list.length?'':'本批次没有节点明细。'
    }
  }catch{if(valid)logState.value='节点记录加载失败，请刷新重试。'}
})
const time = (t:string)=>new Date(t).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
const nodes = computed(()=>{
  const r = run.value
  if (!r) return []
  const phase = phases.indexOf(r.phase)
  const detail = [
    r.inputRows === null ? '读取源数据' : r.inputRows + ' 条输入记录',
    checks.value.length ? checks.value.filter(c=>c.outcome==='PASS').length+' / '+checks.value.length+' 项通过' : 'dbt 模型与规则',
    r.releaseId ? '发布版本 #'+r.releaseId : '生成发布快照',
  ]
  if(r.diagnosticCode==='FLOW_GATE_FAILED') detail[1]=events.value.find(e=>!e.passed)?.nodeName ?? '校验未通过'
  return titles.map((title,i)=>({
    title:i===1 && r.diagnosticCode==='FLOW_GATE_FAILED'?'自定义校验':title, detail:detail[i],
    status: i < phase ? 'SUCCEEDED' as const : i===phase ? r.status :
      r.status==='RUNNING' ? 'WAIT' as const : 'BLOCKED' as const,
  }))
})

async function load(refresh:boolean) {
  loading.value=true
  error.value=false
  runs.value=[]
  try {
    if(refresh){
      sources.value=(await props.request<Overview>('/api/v1/overview')).sources
      if(!current.value && sources.value.length) pick.value=key(sources.value[0])
    }
    if(!current.value) return
    const {workspaceId,datasetId}=current.value.dataset
    const params=new URLSearchParams({workspaceId,datasetId,limit:'10'})
    runs.value=(await props.request<Page>('/api/v1/pipeline-runs?'+params)).runs
    batch.value=runs.value[0]?.batchId
  } catch { error.value=true }
  finally { loading.value=false }
}
watch(run,async (r,_,onCleanup)=>{
  checks.value=[]
  checking.value=false
  if(!r || !current.value) return
  active.value=r.status==='SUCCEEDED'?1:phases.indexOf(r.phase)
  if(!r.hasQualityResults) return
  let valid=true
  onCleanup(()=>{valid=false})
  checking.value=true
  const params=new URLSearchParams({workspaceId:current.value.dataset.workspaceId,batchId:String(r.batchId)})
  try {
    const data=await props.request<{batches:{batchId:number,checks:Check[]}[]}>('/api/v1/quality/results?'+params)
    if(valid) checks.value=data.batches.find(b=>b.batchId===r.batchId)?.checks ?? []
  } catch { if(valid) checks.value=[] }
  finally { if(valid) checking.value=false }
})
const live=ref(false)
const updated=ref('')
const pollError=ref(false)
let polling=false
async function poll(){
  if(!live.value || loading.value || polling || editing.value || !current.value || document.hidden) return
  const source=current.value
  const {workspaceId,datasetId}=source.dataset
  polling=true
  try{
    const params=new URLSearchParams({workspaceId,datasetId,limit:'10'})
    const page=await props.request<Page>('/api/v1/pipeline-runs?'+params)
    if(!live.value || loading.value || editing.value || source!==current.value) return
    runs.value=page.runs
    batch.value=runs.value[0]?.batchId
    updated.value=new Date().toLocaleTimeString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
    pollError.value=false
  }catch{pollError.value=true}
  finally{polling=false}
}
watch(live,enabled=>{updated.value='';pollError.value=false;if(enabled) void poll()})
let timer:number
onMounted(()=>{void load(true);timer=window.setInterval(poll,10000)})
onUnmounted(()=>window.clearInterval(timer))
</script>

<template>
  <section aria-label="任务编排">
    <header>
      <h1>任务编排</h1>
      <select v-if="sources.length" v-model="pick" aria-label="任务数据集" :disabled="loading || editing" @change="live=false;load(false)">
        <option v-for="s in sources" :key="key(s)" :value="key(s)">
          {{ spaces.find(w=>w.slug===s.dataset.workspaceId)?.name }} · {{ s.dataset.name }}
        </option>
      </select>
      <button v-if="!editing" class="secondary" :disabled="loading" @click="load(true)">刷新最新批次</button>
      <button v-if="editable && !editing" class="primary" :disabled="loading" @click="live=false;editing=true">编辑编排</button>
    </header>
    <FlowEditor v-if="editing && current" :dataset="current.dataset" :batches="runs" :request="request" @close="editing=false" />
    <p v-else-if="loading" role="status">正在读取运行记录…</p>
    <p v-else-if="error" role="alert">任务读取失败，请刷新重试。</p>
    <div v-else-if="!sources.length" class="notice">
      <p>当前空间尚未配置指标数据集。注册业务域并完成首次运行后，可在这里编排指标任务。</p>
      <template v-if="canIntake">
        <p>文件导入记录和 PostgreSQL 同步计划在「数据源接入」中管理。</p>
        <button class="secondary" @click="$emit('intake')">前往数据源接入</button>
      </template>
    </div>
    <p v-else-if="!current || !run" class="notice">暂无任务运行记录。</p>
    <template v-else>
      <div class="panel">
        <header>
          <h2>{{ run.datasetId }} <small>运行依赖图</small></h2>
          <label><input type="checkbox" v-model="live"> 监控最新批次 · 10 秒</label>
          <small v-if="live">{{ pollError?'刷新失败，稍后重试':updated?'更新于 '+updated:'正在刷新…' }}</small>
          <select v-model="batch" aria-label="最近十次运行" @change="live=false">
            <option v-for="r in runs" :key="r.batchId" :value="r.batchId">批次 #{{ r.batchId }} · {{ labels[r.status] }} · {{ time(r.startedAt) }}</option>
          </select>
        </header>
        <div class="graph">
          <button v-for="(node,i) in nodes" :key="node.title" :aria-pressed="active===i" @click="active=i">
            <span>0{{ i+1 }} <b :class="node.status">{{ labels[node.status] }}</b></span>
            <strong>{{ node.title }}</strong>{{ node.detail }}
          </button>
        </div>
        <header>
          <small>北京时间 · {{ time(run.startedAt) }} → {{ run.finishedAt ? time(run.finishedAt) : '尚未结束' }}</small>
          <button class="link" @click="$emit('inspect',current.dataset.workspaceId,'runs',run.batchId)">查看批次详情 ↗</button>
        </header>
      </div>
      <article class="panel">
        <header><h2>{{ nodes[active].title }} <small>批次 #{{ run.batchId }}</small></h2>
          <button v-if="active===1 && run.hasQualityResults" class="link" @click="$emit('inspect',current.dataset.workspaceId,'quality',run.batchId)">查看质量报告 ↗</button>
        </header>
        <p v-if="run.diagnosticCode && phases[active]===run.phase">诊断代码 · {{ run.diagnosticCode }}</p>
        <p v-if="nodes[active].status==='BLOCKED'">上游任务未完成，本阶段未执行。</p>
        <p v-else-if="nodes[active].status==='WAIT'">等待上游阶段完成。</p>
        <p v-else-if="active===1 && run.diagnosticCode==='FLOW_GATE_FAILED'">自定义节点未通过，已停止发布。请在执行日志核对实际值与阈值。</p>
        <template v-else-if="active===1">
          <p v-if="checking">正在加载校验结果…</p>
          <p v-else-if="!checks.length">{{ run.hasQualityResults?'无法加载校验结果，请重试。':'本批次未记录校验结果。' }}</p>
          <div v-for="(c,i) in checks" :key="i" class="rule">{{ c.ruleName }}<b :class="c.outcome">{{ outcomes[c.outcome] }}</b></div>
        </template>
        <template v-else-if="active===0">
          <p>{{ run.syncMode ? {snapshot:'全量快照',incremental:'增量同步',partition_snapshot:'分区快照'}[run.syncMode] : '尚未入仓' }} · {{ nodes[0].detail }}</p>
          <p v-if="run.upperRevision!==null">同步位点 {{ run.lowerRevision ?? '起始' }} → {{ run.upperRevision }}</p>
        </template>
        <p v-else>本次产出 {{ run.releaseId ? '#'+run.releaseId : '暂无' }} · 当前生效版本 {{ current.state?.releaseId ? '#'+current.state.releaseId : '暂无' }}</p>
      </article>
      <section class="panel log" aria-label="执行日志">
        <header><h2>执行日志 <small>批次 #{{ run.batchId }} · 北京时间</small></h2>
          <small v-if="events.length">编排版本 {{ events[0].revision }}</small>
        </header>
        <div class="rule"><small>{{ time(run.startedAt) }}</small>启动批次 · 第 {{ run.attempt }} 次尝试</div>
        <p v-if="logState">{{ logState }}</p>
        <div v-for="(e,i) in events" :key="i" class="rule">
          <small>{{ time(e.atTime) }}</small>
          <span>{{ e.nodeName }}
            <template v-if="e.threshold!==null"> · {{ kinds[e.kind] }} {{ e.threshold }}，实际 {{ e.actual }}</template>
            <template v-else-if="e.actual!==null"> · {{ e.actual }} 行</template>
          </span>
          <b :class="e.passed?'PASS':'FAIL'">{{ e.passed?'通过':'未通过' }}</b>
        </div>
        <div v-if="run.finishedAt" class="rule"><small>{{ time(run.finishedAt) }}</small>
          {{ run.releaseId?'发布版本 #'+run.releaseId:run.diagnosticCode }}
          <b :class="run.status">{{ labels[run.status] }}</b>
        </div>
      </section>
    </template>
  </section>
</template>

<style scoped>
.log .rule{justify-content:flex-start;overflow-wrap:anywhere}
.log b{margin-left:auto}
.log p{font-size:13px;color:var(--muted)}
section{container-type:inline-size}
header,.rule,.graph span{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
h1,h2{margin:0 auto 0 0}
h1{font-size:30px}
h2{font-size:19px}
select{max-width:100%;padding:8px;border:1px solid var(--border);border-radius:8px;background:white;color:inherit}
.panel{padding:20px;margin-top:18px}
.graph{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7%;padding:40px 5%;margin:18px 0;background:radial-gradient(#d1e2dc 1px,transparent 1px) 0 0/16px 16px,#f4f9f7;border-radius:10px}
.graph button{position:relative;text-align:left;padding:18px;border-radius:12px;background:white;border:1px solid #b9d4cc;color:var(--muted);box-shadow:var(--shadow);font-size:13px}
.graph button[aria-pressed=true],.graph button:hover{border-color:var(--accent);box-shadow:0 0 0 3px #08756721}
.graph button:not(:last-child)::after{content:'';position:absolute;left:100%;top:50%;width:25%;height:12px;background:#70a69b;clip-path:polygon(0 42%,85% 42%,85% 0,100% 50%,85% 100%,85% 58%,0 58%)}
strong{display:block;color:#192d2a;font-size:18px;margin:12px 0 4px}
small{color:var(--muted);font-size:13px;font-weight:400}
b{font-size:12px;border-radius:6px;padding:3px 9px;background:#edf1f1;color:#526863}
.SUCCEEDED,.PASS{color:var(--accent-dark);background:var(--accent-pale)}
.FAILED,.FAIL,.ERROR,.INTERRUPTED{background:#ffede7;color:#a43b18}
.RUNNING{background:#e4efff;color:#255997}
.rule{border-top:1px solid var(--border);padding:12px 0;font-size:14px}
article header{margin-bottom:14px}
.link{background:none;border:0;color:var(--accent-dark);font-weight:600}
@container(max-width:680px){
  .graph{grid-template-columns:1fr;gap:26px;padding:16px}
  .graph button{padding:10px}
  .graph button:not(:last-child)::after{left:50%;top:100%;width:24px;transform-origin:left center;transform:translateY(-6px) rotate(90deg)}
  .panel{padding:12px}
  h1{font-size:24px}
}
</style>
