<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

interface Asset {
  datasetId: string
  metricId: string
  name: string
  unit: string
  definition: string
  connector: string
  modelName: string
  sources: string[]
  releaseId: number
  batchId: number
  dataAsOf: string
  staleReason: string | null
  projectDigest: string
}
const props = defineProps<{
  workspaceId: string
  initialSearch?: string
  request: <T>(path: string) => Promise<T>
}>()
defineEmits<{ quality: [batch: number] }>()
const assets = ref<Asset[]>([])
const loading = ref(true)
const failed = ref(false)
const search = ref(props.initialSearch ?? '')
const selected = ref('')
const id = (asset: Asset) => asset.datasetId + '/' + asset.metricId
const results = computed(() => assets.value.filter(a =>
  [a.name, a.metricId, a.datasetId, a.modelName, ...a.sources].some(
    v => v.toLowerCase().includes(search.value.trim().toLowerCase()))))
const current = computed(() => results.value.find(a => id(a) === selected.value) ?? results.value[0])
const time = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' })
const stale: Record<string, string> = { SOURCE_LAG: '源数据已过期', REFRESH_FAILED: '刷新失败', RELEASE_PINNED: '已回滚' }

async function load() {
  failed.value = false
  loading.value = true
  try {
    assets.value = await props.request<Asset[]>('/api/v1/assets?workspaceId=' + encodeURIComponent(props.workspaceId))
  } catch {
    failed.value = true
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<template>
  <section class="catalog panel" aria-label="资产目录">
    <header>
      <h2>资产目录 <small>{{ assets.length }} 项指标</small></h2>
      <input v-model="search" type="search" aria-label="搜索资产" placeholder="搜索指标、模型或来源表">
      <button class="secondary" :disabled="loading" @click="load">刷新</button>
    </header>
    <p v-if="loading" role="status">正在读取当前版本…</p>
    <p v-else-if="failed" role="alert">目录暂时无法加载，请刷新重试。</p>
    <p v-else-if="!assets.length">当前版本没有血缘记录，请在完成新版流水线发布后刷新。</p>
    <p v-else-if="!current">未找到匹配的资产。<button class="link" @click="search = ''">清空搜索</button></p>
    <template v-else>
      <nav aria-label="指标列表">
        <button v-for="item in results" :key="id(item)" :aria-pressed="id(item) === id(current)" @click="selected = id(item)">
          <strong>{{ item.name }}</strong>
          <code>{{ item.metricId }}</code>
        </button>
      </nav>
      <article aria-label="指标血缘">
        <div class="title">
          <h3>{{ current.name }} <small>单位 · {{ current.unit }}</small></h3>
          <span v-if="current.staleReason" class="warning">{{ stale[current.staleReason] ?? '数据已过期' }}</span>
        </div>
        <p>{{ current.definition }}</p>
        <div class="flow">
          <div class="stage">
            <b>来源表 · {{ current.connector }}</b>
            <div v-for="table in current.sources" :key="table" class="node">
              <svg viewBox="0 0 24 24" aria-hidden="true"><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14a8 3 0 0 0 16 0V5M4 12a8 3 0 0 0 16 0"/></svg>
              <strong>{{ table.split('.').pop() }}</strong>
              <code>{{ table.split('.')[0] }}</code>
            </div>
          </div>
          <span class="arrow" aria-hidden="true">⟶</span>
          <div class="stage">
            <b>加工模型 · dbt</b>
            <div class="node model">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m8 6-6 6 6 6m8-12 6 6-6 6M14 3l-4 18"/></svg>
              <strong>{{ current.modelName.split('.').pop() }}</strong>
              <code>{{ current.modelName.split('.')[0] }}</code>
            </div>
          </div>
          <span class="arrow" aria-hidden="true">⟶</span>
          <div class="stage">
            <b>发布指标 · {{ current.datasetId }}</b>
            <div class="node metric">
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h16M6 16v-5m6 5V4m6 12V8"/></svg>
              <strong>{{ current.name }}</strong>
              <code>{{ current.metricId }}</code>
            </div>
          </div>
        </div>
        <footer>
          <div><small>生效版本</small><strong>#{{ current.releaseId }}</strong></div>
          <div><small>数据截至 · 北京时间</small><strong>{{ time.format(new Date(current.dataAsOf)) }}</strong></div>
          <div><small>项目摘要</small><code :title="current.projectDigest">{{ current.projectDigest.slice(0, 12) }}</code></div>
          <button class="primary" @click="$emit('quality', current.batchId)">批次 #{{ current.batchId }} 质量报告 →</button>
        </footer>
      </article>
    </template>
  </section>
</template>

<style scoped>
.catalog { overflow: hidden; font-size: 14px; container-type: inline-size; }
header, .title, footer { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
header { padding: 18px 22px; }
h2 { margin-right: auto; }
small, code { font-size: 12px; font-weight: 400; color: var(--muted); }
h2 small, h3 small { margin-left: 8px; }
input { border: 1px solid var(--border); border-radius: 8px; padding: 8px 12px; color: inherit; width: min(265px,100%); }
.catalog > p { padding: 24px; }
.link { border: 0; color: var(--accent); background: none; }
nav { display: grid; grid-template-columns: repeat(auto-fit,minmax(min(180px,100%),1fr)); background: #f7faf9; border-block: 1px solid var(--border); }
nav button { text-align: left; background: transparent; border: 0; padding: 14px 22px; color: inherit; min-width: 0; }
nav button:hover { background: #edf5f0; }
nav button[aria-pressed=true] { background: var(--accent-pale); color: var(--accent-dark); box-shadow: inset 0 -3px var(--accent); }
code { display: block; margin-top: 4px; overflow-wrap: anywhere; }
article { padding: 22px; }
h3 { font-size: 20px; }
.warning { color: #8e5118; background: #fff2d9; padding: 3px 9px; border-radius: 6px; font-size: 12px; }
article p { color: var(--muted); margin: 6px 0 18px; }
.flow { display: grid; grid-template-columns: 1fr 6% 1.15fr 6% 1fr; align-items: center; padding: 24px; border: 1px solid var(--border); border-radius: 12px; background: radial-gradient(#d7e6df .85px, transparent 1px) 0 0/14px 14px,#f7faf8; }
.stage { display: grid; gap: 10px; min-width: 0; overflow-wrap: anywhere; }
.stage b { color: var(--muted); font-size: 12px; }
.node { border: 1px solid #c8dcd5; background: white; border-radius: 10px; padding: 14px; box-shadow: var(--shadow); }
.node strong { font-size: 15px; }
svg { display: block; width: 21px; margin-bottom: 8px; fill: none; stroke: var(--accent); stroke-width: 1.7; stroke-linecap: round; }
.model { border-color: #becfe4; }
.model svg { stroke: #406a9f; }
.metric { background: #115e53; color: white; border-color: #115e53; }
.metric code { color: #d1efe7; }
.metric svg { stroke: #94ebcc; }
.arrow { text-align: center; font-size: 24px; color: #63978a; margin-top: 27px; }
footer { margin-top: 20px; gap: 16px 32px; }
footer strong { display: block; }
footer button { margin-left: auto; }
@container (max-width: 740px) {
  header, article { padding: 15px; }
  h2 { width: 100%; }
  input { flex: 1; min-width: 0; }
  nav { grid-template-columns: repeat(2,minmax(0,1fr)); }
  nav button { padding: 10px; }
  .flow { grid-template-columns: minmax(0,1fr); padding: 14px; }
  .arrow { transform: rotate(90deg); margin: 0 auto; line-height: 30px; }
  svg { float: left; margin: 0 12px 0 0; }
  footer button { margin-left: 0; }
}
</style>
