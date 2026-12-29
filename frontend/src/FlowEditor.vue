<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'

interface Gate {name:string,kind:string,threshold:number,x:number,y:number,sql?:string}
interface Plan {gates:Gate[],links:{source:number,target:number}[]}
interface State { revision:number, draft:string|null, hours:number, activeHours:number,plan:Plan|null }
const props = defineProps<{
  dataset:{ workspaceId:string, datasetId:string }
  batches:{batchId:number,hasQualityResults:boolean}[]
  request:<T>(path:string, init?:RequestInit)=>Promise<T>
}>()
const emit = defineEmits<{ close:[] }>()
const core = ['数据接入','清洗与校验','版本发布']
const empty = ():Plan=>({gates:[],links:[]})
const plan = ref<Plan>(empty())
const names = computed(()=>[...core,...plan.value.gates.map(g=>g.name)])
const linking = ref<number>()
const gate = computed(()=>plan.value.gates[selected.value-3])
const samples=[
  "SELECT COUNT(*) FROM quality_results WHERE outcome = 'PASS'",
  "SELECT COUNT(*) FROM quality_results WHERE outcome <> 'PASS'",
  'SELECT SUM(failures) FROM quality_results',
  'SELECT COUNT(DISTINCT metric_id) FROM metric_lineage',
  'SELECT COUNT(DISTINCT source_table) FROM metric_lineage',
]
const sqlGate=computed(()=>gate.value?.kind.startsWith('SQL_'))
const choices=computed(()=>props.batches.filter(r=>r.hasQualityResults))
const debugBatch=ref(choices.value[0]?.batchId)
const result=ref<{batchId:number,actual:number}>()
const hint=ref('')
async function debug(){
  if(!debugBatch.value || !gate.value?.sql || busy.value) return
  const {workspaceId,datasetId}=props.dataset
  change()
  busy.value=true
  try {
    result.value=await props.request('/api/v1/flow/debug',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({workspaceId,datasetId,batchId:debugBatch.value,sql:gate.value.sql})})
  } catch(e) {
    hint.value=e instanceof Error && e.message==='HTTP 400'?'语句不支持，请参考示例。':'无法调试，请检查批次和权限。'
  } finally {busy.value=false}
}
const defaults = [-1,0,1,4,68,50,24,96,68]
const draft = ref([...defaults])
const state = ref<State>()
const selected = ref(1)
watch(selected,()=>{result.value=undefined;hint.value=''})
const hours = ref(1)
const busy = ref(false)
const message = ref('')
const confirm = ref(false)
const board = ref<HTMLElement>()
const describe = (h:number)=>h===0?'暂停自动调度':h===1?'每小时': '每 '+h+' 小时'
const dirty = computed(()=>state.value && (hours.value!==state.value.hours ||
  JSON.stringify(plan.value)!==JSON.stringify(state.value.plan ?? empty()) ||
  JSON.stringify(draft.value)!==JSON.stringify(JSON.parse(state.value.draft ?? 'null') ?? defaults)))
const invalid = computed(()=>names.value.some(n=>!n.trim()) || new Set(names.value.map(n=>n.trim())).size!==names.value.length
  || plan.value.gates.some(g=>!Number.isInteger(g.threshold)||g.threshold<0||g.threshold>1000000000))
const links = computed(()=>[...draft.value.slice(0,3).map((source,target)=>({source,target})).filter(l=>l.source>=0),...plan.value.links])
const issue = computed(()=>{
  if(invalid.value) return '请填写唯一节点名及 0 到 10 亿之间的整数阈值。'
  const path=names.value.map(()=>names.value.map(()=>false))
  for(const {source,target} of links.value) path[source][target]=true
  for(const k of path.keys()) for(const row of path) if(row[k])
    for(const j of path.keys()) row[j] ||= path[k][j]
  if(path.some((row,i)=>row[i])) return '检测到循环依赖，请删除回路连线。'
  if(plan.value.gates.some((g,i)=>g.kind.startsWith('SQL_') && (!path[1][i+3] || !g.sql?.trim()))) return 'SQL 节点需要填写查询并依赖清洗与校验。'
  if(draft.value.slice(0,3).some((p,i)=>p!==i-1)) return '接入是起点，清洗依赖接入，发布必须依赖清洗与校验。'
  return path.some((row,i)=>i>=3 && (!path[0][i]||!row[2]))?'每个校验节点都必须连接到从接入至发布的路径。':''
})
function position(i:number){
  return i>=3 ? plan.value.gates[i-3] : {x:draft.value[3+i*2],y:draft.value[4+i*2]}
}
function point(i:number){
  const {x,y}=position(i)
  return {x:10+.8*x,y:20+.6*y}
}
const edges = computed(()=>links.value.map(l=>({from:point(l.source),to:point(l.target)})))
function add(sql=false){
  let n=1
  const prefix=sql?'SQL 检查 ':'输入校验 '
  while(names.value.includes(prefix+n)) n++
  const i=names.value.length
  plan.value.gates.push({name:prefix+n,kind:sql?'SQL_MIN':'MIN_ROWS',sql:sql?samples[0]:undefined,threshold:1,x:[50,23,77,23,77,50,4,96][i-3],y:[90,20,20,88,88,55,18,18][i-3]})
  plan.value.links.push({source:sql?1:0,target:i},{source:i,target:2})
  selected.value=i
  linking.value=undefined
  change()
}
function remove(){
  const i=selected.value
  plan.value.gates.splice(i-3,1)
  const shift=(v:number)=>v>i?v-1:v
  plan.value.links=plan.value.links.filter(l=>l.source!==i&&l.target!==i)
    .map(l=>({source:shift(l.source),target:shift(l.target)}))
  selected.value=1
  linking.value=undefined
  change()
}
function choose(target:number){
  const source=linking.value
  if(source===undefined){selected.value=target;return}
  linking.value=undefined
  if(source===target || (source<3 && target<3) || links.value.some(l=>l.source===source&&l.target===target)){
    message.value='请选择不同的节点，避免重复连线。主流程请使用上游依赖设置。'
    return
  }
  plan.value.links.push({source,target})
  change()
}
function change(){
  result.value=undefined
  hint.value=''
  message.value=''
  confirm.value=false
}
function reset(){
  draft.value=[...defaults]
  linking.value=undefined
  plan.value.links=plan.value.gates.flatMap((g,i)=>[{source:g.kind.startsWith('SQL_')?1:0,target:i+3},{source:i+3,target:2}])
  change()
}
let drag:{id:number,x:number,y:number,left:number,top:number}|undefined
function start(e:PointerEvent,i:number){
  if(busy.value || linking.value!==undefined || !e.isPrimary || e.button!==0) return
  selected.value=i
  const el=e.currentTarget as HTMLElement
  el.setPointerCapture(e.pointerId)
  drag={id:e.pointerId,x:e.clientX,y:e.clientY,left:position(i).x,top:position(i).y}
}
function move(e:PointerEvent,i:number){
  if(!drag || drag.id!==e.pointerId || !board.value || busy.value) return
  const box=board.value.getBoundingClientRect()
  const clamp=(n:number)=>Math.min(100,Math.max(0,Math.round(n)))
  const x=clamp(drag.left+(e.clientX-drag.x)*125/box.width)
  const y=clamp(drag.top+(e.clientY-drag.y)*100/.6/box.height)
  if(i>=3) Object.assign(plan.value.gates[i-3],{x,y})
  else draft.value.splice(3+i*2,2,x,y)
  change()
}
async function sync(action:'load'|'save'|'apply'){
  if(busy.value) return
  busy.value=true
  change()
  const {workspaceId,datasetId}=props.dataset
  try{
    const next=action==='load'
      ? await props.request<State>('/api/v1/flow?'+new URLSearchParams({workspaceId,datasetId}))
      : await props.request<State>('/api/v1/flow',{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({workspaceId,datasetId,draft:draft.value,plan:plan.value,hours:hours.value,revision:state.value?.revision,apply:action==='apply'})})
    state.value=next
    plan.value=next.plan?JSON.parse(JSON.stringify(next.plan)):empty()
    linking.value=undefined
    if(action==='load') selected.value=1
    draft.value=next.draft?JSON.parse(next.draft):[...defaults]
    hours.value=next.hours
    message.value=action==='load'?'':action==='save'?'草稿已保存，调度配置未变。':'调度配置已更新。'
  }catch(e){
    message.value=e instanceof Error && e.message==='HTTP 409'?'版本已更新，请重新加载后再编辑。':e instanceof Error && e.message==='HTTP 400'?'配置无效，请检查依赖和 SQL 语句。':'操作失败，请检查权限或重试。'
  }finally{busy.value=false}
}
onMounted(()=>sync('load'))
</script>

<template>
  <section class="panel" aria-label="编排编辑器">
    <header>
      <h2>{{ dataset.datasetId }} · 编排草稿</h2>
      <small v-if="state">版本 {{ state.revision }} · {{ dirty?'未保存':'已同步' }}</small>
      <button class="secondary" :disabled="busy" @click="sync('load')">重新加载</button>
      <button class="secondary" :disabled="busy" @click="emit('close')">返回运行图</button>
    </header>
    <p v-if="message" role="status">{{ message }}</p>
    <fieldset v-if="state" :disabled="busy">
      <header class="tools">
        <button class="primary" :disabled="plan.gates.length>=8" @click="add()">＋ 添加校验节点</button>
        <button class="secondary" :disabled="plan.gates.length>=8" @click="add(true)">＋ SQL 任务</button>
        <button class="secondary" @click="linking=linking===undefined?selected:undefined">{{ linking===undefined?'从选中节点连线':'取消连线' }}</button>
        <small>{{ linking===undefined?'可添加 8 个校验节点，点击节点修改规则。':'从「'+names[linking]+'」出发，请点击终点。' }}</small>
      </header>
      <div class="layout">
        <div class="scroll">
          <div ref="board" class="board">
            <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
              <template v-for="(edge,i) in edges" :key="i">
                <g v-if="edge" :stroke="issue?'#ba522f':'#228673'">
                  <line :x1="edge.from.x" :y1="edge.from.y" :x2="edge.to.x" :y2="edge.to.y"
                    vector-effect="non-scaling-stroke" stroke-width="2" />
                  <path d="M-0.9 -1.6 L0.4 0 L-0.9 1.6" fill="none" vector-effect="non-scaling-stroke" stroke-width="3"
                    :transform="'translate('+((edge.from.x+edge.to.x)/2)+' '+((edge.from.y+edge.to.y)/2)+') rotate('+(Math.atan2(edge.to.y-edge.from.y,edge.to.x-edge.from.x)*180/Math.PI)+')'" />
                </g>
              </template>
            </svg>
            <button v-for="(name,i) in names" :key="i" :title="name" :aria-pressed="selected===i" :class="{custom:i>=3}"
              :style="{left:point(i).x+'%',top:point(i).y+'%'}" @click="choose(i)"
              @pointerdown="start($event,i)" @pointermove="move($event,i)" @lostpointercapture="drag=undefined">
              <small>{{ String(i+1).padStart(2,'0') }} ⠿</small>{{ name || '未命名' }}
            </button>
          </div>
        </div>
        <aside>
          <h3>节点设置</h3>
          <label>当前节点<select v-model="selected" @change="linking=undefined"><option v-for="(n,i) in names" :key="i" :value="i">{{ n }}</option></select></label>
          <template v-if="gate">
            <label>节点名称<input v-model="gate.name" maxlength="24" @input="change"></label>
            <label v-if="sqlGate">通过条件<select v-model="gate.kind" @change="change">
              <option value="SQL_MIN">结果 ≥ 阈值</option><option value="SQL_MAX">结果 ≤ 阈值</option>
            </select></label>
            <label v-else>检查规则<select v-model="gate.kind" @change="change">
              <option value="MIN_ROWS">最少输入行数</option><option value="MAX_ROWS">最多输入行数</option><option value="MIN_DAYS">最少覆盖天数</option>
            </select></label>
            <label>阈值<input v-model.number="gate.threshold" type="number" min="0" max="1000000000" @input="change"></label>
            <button class="secondary bad" @click="remove">删除节点</button>
          </template>
          <label v-else>上游依赖<select v-model="draft[selected]" @change="change">
            <option :value="-1">无上游</option>
            <option v-for="(n,i) in core" :key="i" :value="i" :disabled="i===selected">{{ n }}</option>
          </select></label>
          <button class="secondary" @click="reset">恢复默认布局与依赖</button>
        </aside>
      </div>
      <section v-if="sqlGate && gate" class="debug" aria-label="SQL 调试">
        <header><strong>SQL 调试</strong>
          <select aria-label="查询示例" :value="''" @change="gate.sql=($event.target as HTMLSelectElement).value;change()">
            <option value="" disabled>载入查询示例</option>
            <option v-for="(sample,i) in samples" :key="i" :value="sample">{{ ['通过规则数','未通过规则数','失败条数合计','指标数','来源表数'][i] }}</option>
          </select>
          <small>只读查询批次记录，调试不会发布数据。</small>
        </header>
        <textarea aria-label="任务 SQL" v-model="gate.sql" @input="change" maxlength="500" spellcheck="false" />
        <header>
          <select aria-label="调试批次" v-model="debugBatch" @change="change">
            <option v-for="b in choices" :key="b.batchId" :value="b.batchId">批次 #{{ b.batchId }}</option>
          </select>
          <button class="primary" :disabled="!debugBatch || !gate.sql?.trim() || invalid" @click="debug">运行调试</button>
          <span v-if="!debugBatch">最近批次没有可调试的质量记录。</span>
          <span v-if="hint" class="bad" role="alert">{{ hint }}</span>
          <strong v-if="result" role="status">批次 #{{ result.batchId }} · 返回 {{ result.actual }} · {{ (gate.kind==='SQL_MIN'?result.actual>=gate.threshold:result.actual<=gate.threshold)?'通过':'未通过' }}</strong>
        </header>
      </section>
      <header class="tools" v-if="plan.links.length">
        <small>点击移除连线</small>
        <button v-for="(l,i) in plan.links" :key="i" class="edge" @click="plan.links.splice(i,1);change()">{{ names[l.source] }} → {{ names[l.target] }} ×</button>
      </header>
      <p :class="{bad:issue}" aria-live="polite">{{ issue || '✓ 依赖校验通过' }} · 拖动节点调整位置，执行顺序由依赖决定。</p>
      <footer>
        <label>自动调度<select v-model="hours" @change="change">
          <option v-for="h in [1,6,12,24,0]" :key="h" :value="h">{{ describe(h) }}</option>
        </select></label>
        <small>当前配置 · {{ describe(state.activeHours) }}</small>
        <button class="secondary" :disabled="invalid" @click="sync('save')">保存草稿</button>
        <button class="primary" :disabled="!!issue" @click="confirm=true">应用调度</button>
      </footer>
      <small>以北京时间零点为起点，需启动 scheduler 服务。暂停只阻止新的定时批次，手动执行和运行中的批次不受影响。</small>
      <footer v-if="confirm" class="confirm">
        {{ dataset.datasetId }} · {{ describe(state.activeHours) }} → {{ describe(hours) }}
        <button class="secondary" @click="confirm=false">取消</button>
        <button class="primary" @click="sync('apply')">确认应用</button>
      </footer>
    </fieldset>
  </section>
</template>

<style scoped>
.debug{margin-top:16px;background:#f4f8f7;padding:14px;border-radius:10px}
.debug select{width:auto;max-width:100%}
.debug textarea{box-sizing:border-box;width:100%;min-height:84px;background:#122c28;color:#cdffeb;border:0;border-radius:8px;padding:13px;margin:12px 0;font:14px/1.6 Consolas,monospace;resize:vertical}
.panel{margin-top:18px;padding:20px}
header,footer{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
h2,footer small{margin:0 auto 0 0}
fieldset{min-width:0;padding:0;margin:0;border:none}
.layout{display:grid;grid-template-columns:minmax(0,1fr) 220px;gap:18px;margin-top:20px}
.scroll{overflow:auto;border:1px solid var(--border);border-radius:12px}
.board{position:relative;height:100%;min-height:330px;min-width:580px;background:radial-gradient(#c7dad3 1px,transparent 1px) 0 0/16px 16px,#f5f9f7}
.board button.custom{border-color:#6098be;background:#eef7ff;color:#245579;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.board button.custom[aria-pressed=true]{background:#225784}
.tools{margin-top:16px;justify-content:flex-start}
.edge{color:var(--accent-dark);background:var(--accent-pale);border:0;border-radius:7px;padding:6px 10px;font-size:13px;overflow-wrap:anywhere}
svg{position:absolute;width:100%;height:100%}
.board button{position:absolute;transform:translate(-50%,-50%);width:114px;touch-action:none;user-select:none;cursor:grab;padding:13px 5px;border:1px solid #a9c9bf;border-radius:10px;background:white;color:#173a31;box-shadow:var(--shadow);font-weight:600}
.board button[aria-pressed=true]{z-index:1;color:white;background:var(--accent-dark)}
.board button small{display:block;color:inherit;opacity:.8}
aside{display:grid;align-content:start;gap:14px}
h3{margin:0}
select,input{min-width:0;width:100%;padding:9px;border:1px solid var(--border);border-radius:8px;background:white;color:inherit}
footer select{width:auto}
label{display:grid;gap:5px;font-size:14px}
footer{border-top:1px solid var(--border);padding:16px 0}
footer label{display:flex;align-items:center;gap:10px}
small{color:var(--muted)}
p{color:var(--accent);font-size:14px}
.bad{color:#a43b18}
.confirm{margin-top:14px;background:#edf7f3;padding:14px}
@container(max-width:900px){.layout{grid-template-columns:minmax(0,1fr)}.panel{padding:12px}}
</style>
