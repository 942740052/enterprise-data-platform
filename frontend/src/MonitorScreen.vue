<script setup lang="ts">
import { computed, ref } from 'vue'
import { batchSeconds, type Overview, type Batch } from './operations'

const props = defineProps<{
  spaces: { slug:string, name:string }[]
  data?: Overview
  loading:boolean
  failed:boolean
  scope:string
  alerts:{title:string,detail:string,severity:number,action:()=>void}[]
}>()
const emit = defineEmits<{
  filter:[scope:string]
  refresh:[]
  close:[]
  inspect:[slug:string,panel:'runs'|'quality'|'assets',batch?:number,dataset?:string]
}>()
const states = computed(()=>props.data?.sources.flatMap(s=>s.state?[s.state]:[]) ?? [])
const sum = (k:'checks'|'passed'|'metricCount')=>states.value.reduce((n,s)=>n+s[k],0)
const checks = computed(()=>sum('checks'))
const passed = computed(()=>sum('passed'))
const rate = (a:number,b:number)=>b?Number((100*a/b).toFixed(1))+'%':'—'
const score = computed(()=>rate(passed.value,checks.value))
const records = computed(()=>props.data?.batches.slice().reverse() ?? [])
const running = computed(()=>records.value.filter(b=>b.status==='RUNNING').length)
const done = computed(()=>records.value.length-running.value)
const success = computed(()=>records.value.filter(b=>b.status==='SUCCEEDED').length)
const names = { SUCCEEDED:'成功', FAILED:'失败', INTERRUPTED:'中断', RUNNING:'运行中' }
const stamp = (s:string)=>new Date(s).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
const spaceName=(slug:string)=>props.spaces.find(s=>s.slug===slug)?.name
const seconds=(b:Batch)=>batchSeconds(b,props.data!.asOf) ?? 0
const valid=(b:Batch)=>batchSeconds(b,props.data!.asOf)!==null
const elapsed=(b:Batch)=>valid(b)?seconds(b).toFixed(2)+' 秒':'时间异常'
const completed=computed(()=>records.value.filter(b=>b.finishedAt && valid(b)))
const average=computed(()=>completed.value.length?(completed.value.reduce((n,b)=>n+seconds(b),0)/completed.value.length).toFixed(2)+' 秒':'—')
const peak=computed(()=>Math.ceil(Math.max(1,...records.value.filter(valid).map(seconds))/4)*4)
const hover=ref<number>()
const selected=computed(()=>records.value.find(b=>b.batchId===hover.value)??records.value.at(-1))
const x=(i:number)=>100*(i+.5)/records.value.length
const y=(b:Batch)=>100*(1-seconds(b)/peak.value)
const segments=computed(()=>{
  const groups:string[][]=[]
  records.value.forEach((b,i)=>{
    if(!valid(b)) return
    if(!i||!valid(records.value[i-1])) groups.push([])
    groups[groups.length-1].push(x(i)+','+y(b))
  })
  return groups.filter(g=>g.length>1)
})
const metricIcons=[
 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
 'M2 12h5l3-9 4 18 3-9h5',
 'M22 12a10 10 0 1 1-10-10M7 11l5 5L22 4',
 'M10 4q2-3 4 0l8 14q1 3-2 3H4q-3 0-2-3zM12 9v5m0 3v.3'
]
const cards=computed(()=>[
  {title:'已发布指标',value:sum('metricCount'),note:props.data?.sources.length+' 个登记数据集'},
  {title:'近期运行批次',value:records.value.length,note:running.value+' 个运行中'},
  {title:'已结束批次成功率',value:rate(success.value,done.value),note:success.value+' 成功 · '+(done.value-success.value)+' 失败或中断'},
  {title:'当前告警',value:props.alerts.length,note:props.alerts.filter(a=>a.severity===0).length+' 项运行或质量异常'},
])
const board=ref<HTMLElement>()
const fullscreenError=ref(false)
async function fullscreen(){
  try{
    if(document.fullscreenElement) await document.exitFullscreen()
    else await board.value?.requestFullscreen()
  }catch{fullscreenError.value=true}
}
</script>

<template>
  <section class="screen" aria-label="监控大屏" ref="board">
    <div class="wrap">
      <header>
        <button class="back" aria-label="返回运行总览" @click="emit('close')">←</button>
        <h1>数据中台<span> / </span>监控大屏</h1>
        <small class="clock" :class="{offline:failed}">{{ failed?'连接异常':data?stamp(data.asOf)+' · 北京时间':'更新中' }} · 10 秒刷新</small>
        <select aria-label="大屏工作空间" :value="scope" @change="hover=undefined;emit('filter',($event.target as HTMLSelectElement).value)">
          <option value="">全部运维空间</option>
          <option v-for="s in spaces" :key="s.slug" :value="s.slug">{{ s.name }}</option>
        </select>
        <button :disabled="loading" @click="emit('refresh')">刷新</button>
        <button class="expand" aria-label="切换全屏" title="切换全屏" @click="fullscreen"><svg viewBox="0 0 24 24"><path d="M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6"/></svg></button>
      </header>
      <p v-if="fullscreenError" role="alert">浏览器未允许全屏，请使用浏览器全屏功能。</p>
      <p v-if="failed" role="alert">暂无可用数据，请检查连接和权限。稍后自动重试。</p>
      <p v-else-if="!data" role="status">正在读取运行数据…</p>
      <template v-else>
        <div class="cards">
          <article v-for="(card,i) in cards" :key="card.title">
            <div class="icon"><svg viewBox="0 0 24 24"><path :d="metricIcons[i]"/></svg></div>
            <div>{{ card.title }}<strong>{{ card.value }}</strong><small>{{ card.note }}</small></div>
          </article>
        </div>
        <div class="tiles">
          <section class="trend" aria-label="任务运行趋势">
            <div class="row"><h2>任务耗时趋势</h2><small>最近 {{ records.length }} 次 · 平均 {{ average }}</small></div>
            <template v-if="selected">
              <div class="legend"><span>成功</span><span>失败或中断</span><span>运行中</span>
                <small v-if="records.some(b=>!valid(b))">时间异常的批次不计耗时</small>
              </div>
              <div class="plot" @mouseleave="hover=undefined">
                <div v-for="n in 5" :key="n" class="guide" :style="{top:(n-1)*25+'%'}"><small>{{ peak*(5-n)/4 }}s</small></div>
                <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                  <defs><linearGradient id="area" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#32ddc2" stop-opacity=".32"/><stop offset="1" stop-color="#32ddc2" stop-opacity=".01"/></linearGradient></defs>
                  <g v-for="(line,i) in segments" :key="i">
                    <polygon :points="line.join(' ')+' '+line[line.length-1].split(',')[0]+',100 '+line[0].split(',')[0]+',100'" fill="url(#area)"/>
                    <polyline :points="line.join(' ')" stroke="#50e5ce" stroke-width="2.5" vector-effect="non-scaling-stroke" fill="none"/>
                  </g>
                </svg>
                <button v-for="(b,i) in records" :key="b.batchId" :class="[b.status,{picked:b===selected}]"
                  :aria-label="'批次 #'+b.batchId+' '+names[b.status]+' '+elapsed(b)" @mouseenter="hover=b.batchId" @focus="hover=b.batchId"
                  @blur="hover=undefined" @click="emit('inspect',b.workspaceId,'runs',b.batchId)">
                  <i v-if="valid(b)" :style="{top:y(b)+'%'}"></i>
                  <span v-if="i%Math.ceil(records.length/6)===0">#{{ b.batchId }}</span>
                </button>
              </div>
              <button class="detail" @click="emit('inspect',selected.workspaceId,'runs',selected.batchId)">
                <b>#{{ selected.batchId }} · {{ spaceName(selected.workspaceId) }}</b>
                <small>{{ stamp(selected.startedAt) }}</small>
                <b :class="selected.status">{{ names[selected.status] }} · {{ elapsed(selected) }} ↗</b>
              </button>
            </template>
            <p v-else>暂无运行批次</p>
          </section>
          <section class="quality" aria-label="质量评分">
            <div class="row"><h2>质量评分</h2><small>各数据集最新批次</small></div>
            <div class="ring" :style="{'--score':checks?score:'0%'}">
              <div><strong>{{ score }}</strong><small>规则通过率</small></div>
            </div>
            <div class="row totals"><span>通过 {{ passed }} / {{ checks }} 项</span><small>未通过 {{ checks-passed }} 项</small></div>
            <button class="meter" v-for="s in states.filter(s=>s.checks)" :key="s.batchId" @click="emit('inspect',s.workspaceId,'quality',s.batchId)">
              {{ s.datasetId }}<span><i :style="{width:rate(s.passed,s.checks)}"></i></span>{{ s.passed }}/{{ s.checks }} ↗
            </button>
          </section>
          <section aria-label="资产分布">
            <div class="row"><h2>数据资产分布</h2><small>按发布指标数 · 点击查看血缘</small></div>
            <div v-for="{dataset:d,state:s} in data.sources" class="asset" :key="d.workspaceId+d.datasetId">
              <button :disabled="!s?.metricCount" @click="emit('inspect',d.workspaceId,'assets',undefined,d.datasetId)">
                <b>{{ d.name }}</b><small>{{ s?.connector ?? '待接入' }} · {{ d.datasetId }}</small>
              </button>
              <div class="share"><i :style="{width:sum('metricCount')?rate(s?.metricCount??0,sum('metricCount')):'0%'}"></i></div>
              <b>{{ s?.metricCount??0 }} 项</b>
              <button v-if="s" :class="s.status" @click="emit('inspect',d.workspaceId,'runs',s.batchId)">#{{ s.batchId }} · {{ names[s.status] }} ↗</button>
              <small v-else>尚未运行</small>
            </div>
            <p v-if="!data.sources.length">暂无登记数据集</p>
          </section>
          <section class="alerts" aria-label="异常告警">
            <div class="row"><h2>异常告警</h2><small>{{ alerts.length }} 项待关注</small></div>
            <button v-for="(a,i) in alerts" :key="i" @click="a.action()" :class="{urgent:a.severity===0}">
              <b>!</b><span>{{ a.title }}<small>{{ a.detail }}</small></span>↗
            </button>
            <p v-if="!alerts.length">{{ data.sources.length?'当前没有待处理告警':'暂无登记数据集' }}</p>
          </section>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.screen{--mint:#54e4c4;--line:#253e50;--soft:#9bb2c5;min-height:100dvh;background:radial-gradient(ellipse at 10% -15%,#0c3440,transparent 52%),#08131f;color:#edf6ff;font-size:14px;font-variant-numeric:tabular-nums;color-scheme:dark}
.screen:fullscreen{overflow:auto}
.wrap{max-width:1920px;margin:auto;padding:0 clamp(16px,3vw,60px) 28px}
header,.row,.legend,.detail,.meter,.alerts button,.asset,article{display:flex;align-items:center;gap:14px}
header{padding:22px 0;flex-wrap:wrap}
h1{font-size:24px;margin-right:auto;letter-spacing:1px}
h1 span{color:var(--mint);margin:0 5px;font-weight:400}
small,.legend{color:var(--soft);font-size:13px}
button,select{border:none;background:transparent;color:inherit;padding:0}
button:not(:disabled):hover:not(.FAILED,.INTERRUPTED,.RUNNING){color:var(--mint)}
button:disabled{cursor:default}
header button,select{background:#112536;border:1px solid #2c485a;border-radius:8px;padding:8px 13px}
.back,.expand{display:grid;place-items:center;width:38px;height:38px;padding:0;font-size:21px}
svg{width:19px;height:19px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linejoin:round;stroke-linecap:round}
.clock:before,.legend span:before{content:'';display:inline-block;width:7px;height:7px;margin-right:8px;border-radius:50%;background:var(--mint);vertical-align:2px}
.clock:before{box-shadow:0 0 10px #39edacaa}
.clock.offline:before,.legend span:nth-child(2):before{background:#ff8186}
.legend span:nth-child(3):before{background:#74b8ff}
.cards,.tiles{display:grid;gap:18px;grid-template-columns:repeat(4,minmax(0,1fr))}
.tiles{margin-top:18px;grid-template-columns:minmax(0,1.85fr) minmax(360px,1fr)}
article,.tiles>section{background:linear-gradient(120deg,#132938,#101e30 86%);border:1px solid var(--line);border-radius:16px;padding:22px 24px}
article{--tone:var(--mint);color:#c2d3e0;gap:18px}
article:nth-child(2){--tone:#82baff}
article:nth-child(3){--tone:#b7a3ff}
article:nth-child(4){--tone:#ffc36c}
.icon{flex:none;background:color-mix(in srgb,var(--tone) 11%,transparent);border-radius:15px;width:54px;height:54px;color:var(--tone);display:grid;place-items:center}
.icon svg{width:27px;height:27px}
strong{font-size:clamp(28px,2.6vw,48px);line-height:1.25;color:white;letter-spacing:-1px;display:block;margin:2px 0;font-weight:650}
.row,.detail{justify-content:space-between;flex-wrap:wrap}
h2{font-size:18px}
.row:not(.totals){margin-bottom:16px}
.legend{flex-wrap:wrap;gap:5px 18px}
.legend small{margin-left:auto}
.trend{display:flex;flex-direction:column}
.plot{display:flex;flex:1;position:relative;min-height:170px;margin:24px 0 54px 35px}
.guide{position:absolute;left:0;right:0;border-top:1px dashed #2c4557;pointer-events:none}
.guide small{position:absolute;right:calc(100% + 9px);transform:translateY(-50%);font-size:12px}
.plot svg{position:absolute;inset:0;width:100%;height:100%;stroke:none;overflow:visible}
.SUCCEEDED{color:var(--mint)}
.FAILED,.INTERRUPTED{color:#ff8186}
.RUNNING{color:#74b8ff}
.plot button{flex:1;position:relative;min-width:0}
.plot button:after{position:absolute;content:'';top:calc(100% + 8px);height:5px;left:5%;right:5%;border-radius:2px;background:currentColor}
.plot button.picked{background:#ffffff0a}
.plot button i{position:absolute;left:50%;transform:translate(-50%,-50%);height:9px;width:9px;border-radius:50%;background:currentColor;border:2px solid #112535}
.plot button.picked i{width:13px;height:13px;box-shadow:0 0 0 4px #ffffff24}
.plot button span{position:absolute;left:50%;transform:translateX(-50%);top:calc(100% + 18px);color:var(--soft);font-size:12px}
.detail{background:#091a29;border-radius:9px;padding:12px 16px}
.ring{width:clamp(142px,17vh,210px);aspect-ratio:1;border-radius:50%;background:conic-gradient(var(--mint) 0%,#44aaf7 var(--score),#294457 var(--score) 100%);margin:12px auto 18px;padding:12px;box-shadow:0 0 34px #28cfa016}
.ring div{display:grid;align-content:center;text-align:center;border-radius:50%;background:#112334;height:100%}
.ring strong{font-size:30px}
.totals{border-bottom:1px solid var(--line);padding-bottom:10px}
.meter{width:100%;margin-top:12px;font-size:13px}
.meter span,.share{flex:1;background:#273f53;height:6px;border-radius:4px;overflow:hidden}
.meter i,.share i{display:block;height:100%;border-radius:4px;background:linear-gradient(90deg,#349bc2,var(--mint))}
.asset,.alerts button{width:100%;padding:14px 0;text-align:left;border-top:1px solid var(--line)}
.asset button:first-child{text-align:left;width:34%;overflow-wrap:anywhere}
.asset small,.alerts small{display:block;margin-top:3px;overflow-wrap:anywhere}
.asset:nth-child(odd) .share i{background:linear-gradient(90deg,#5376d4,#95b9ff)}
.asset button:last-child{min-width:112px;text-align:right}
.alerts button span{flex:1}
.alerts button b{border-radius:9px;padding:4px 12px;background:#493c2c;color:#ffbf66}
.alerts button.urgent b{background:#502c3a;color:#ff8186}
p{padding:16px 0;color:var(--soft)}
@media(max-width:1120px){
 article,.tiles>section{padding:17px}
 article{gap:10px}
 .icon{width:38px;height:38px}
 .clock{order:2;width:100%}
 .cards,.tiles{gap:12px}
}
@media(max-width:950px){
 .cards{grid-template-columns:repeat(2,minmax(0,1fr))}
 .tiles{grid-template-columns:minmax(0,1fr)}
}
@media(max-width:600px){
 header,.asset,.detail{gap:8px;flex-wrap:wrap}
 h1{font-size:20px;width:calc(100% - 50px)}
 article{display:block;position:relative;padding:14px 10px;font-size:13px}
 .icon{display:none}
 small,.legend{font-size:12px}
 .asset button:first-child{width:100%}
 .legend small{margin-left:0}
 .plot{margin-right:8px}
 .detail small{order:3;width:100%}
}
</style>
