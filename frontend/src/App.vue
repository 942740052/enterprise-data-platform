<script setup lang="ts">
import Keycloak from 'keycloak-js'
import { computed, onMounted, ref } from 'vue'
import OperationsOverview from './OperationsOverview.vue'
import SourceCenter from './SourceCenter.vue'
import TaskFlow from './TaskFlow.vue'
import AccessCenter from './AccessCenter.vue'
import SqlWorkbench from './SqlWorkbench.vue'
import MetricDashboard from './MetricDashboard.vue'
import PipelineHistory from './PipelineHistory.vue'
import QualityCenter from './QualityCenter.vue'
import ReleaseCenter from './ReleaseCenter.vue'
import AssetCatalog from './AssetCatalog.vue'

interface Workspace {
  slug: string
  name: string
  description: string
  canViewPipelineRuns: boolean
  canManageReleases: boolean
  canManageAccess: boolean
  canQuerySql: boolean
}

const identity = new Keycloak({
  url: new URL('/auth', window.location.origin).href,
  realm: 'platform',
  clientId: 'platform-web',
})
const state = ref<'loading' | 'signed-out' | 'ready' | 'failed'>('loading')
const username = ref('')
const workspaces = ref<Workspace[]>([])
const managed = computed(() => workspaces.value.filter(w => w.canViewPipelineRuns))
const homePanel = ref<'overview' | 'screen' | 'sources' | 'flow' | 'access' | 'sql' | 'spaces'>('overview')
const querySpaces = computed(() => workspaces.value.filter(w => w.canQuerySql))
const showSources = computed(() => homePanel.value === 'sources')
const admins = computed(() => workspaces.value.filter(w => w.canManageAccess))
const showAccess = computed(() => homePanel.value === 'access')
const overviewVisible = computed(() => homePanel.value === 'overview' && managed.value.length > 0 && !selectedWorkspace.value)
const focusedBatch = ref<number>()
const focusedDataset = ref('')
const selectedWorkspace = ref<Workspace | null>(null)
const activePanel = ref<'metrics' | 'assets' | 'runs' | 'quality' | 'releases'>('metrics')
const qualityBatch = ref<number | null>(null)
const home = new URL('/', window.location.origin).href

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  await identity.updateToken(30)
  const headers = new Headers(init?.headers)
  headers.set('Authorization', `Bearer ${identity.token}`)
  const response = await fetch(path, {
    ...init,
    headers,
  })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json() as Promise<T>
}

onMounted(async () => {
  try {
    const authenticated = await identity.init({
      onLoad: 'check-sso',
      checkLoginIframe: false,
      pkceMethod: 'S256',
    })
    if (!authenticated) {
      state.value = 'signed-out'
      return
    }
    const [session, visibleWorkspaces] = await Promise.all([
      request<{ username: string }>('/api/v1/session'),
      request<Workspace[]>('/api/v1/workspaces'),
    ])
    username.value = session.username
    workspaces.value = visibleWorkspaces
    state.value = 'ready'
  } catch {
    state.value = 'failed'
  }
})

async function beginSession(action: 'login' | 'logout') {
  try {
    if (action === 'login') await identity.login({ redirectUri: home })
    else await identity.logout({ redirectUri: home })
  } catch {
    state.value = 'failed'
  }
}

function refreshPage() {
  window.location.reload()
}

function openWorkspace(workspace: Workspace) {
  homePanel.value = 'spaces'
  focusedBatch.value = undefined
  focusedDataset.value = ''
  activePanel.value = 'metrics'
  selectedWorkspace.value = workspace
  window.scrollTo(0, 0)
}

function goHome(panel: typeof homePanel.value = 'spaces') {
  homePanel.value = panel
  selectedWorkspace.value = null
  window.scrollTo(0, 0)
}

function inspect(slug: string, panel: 'assets' | 'runs' | 'quality' | 'releases', batch?: number, dataset?: string) {
  const workspace = managed.value.find(w => w.slug === slug)
  if (!workspace) return
  openWorkspace(workspace)
  activePanel.value = panel
  if (panel === 'runs') focusedBatch.value = batch
  if (panel === 'assets') focusedDataset.value = dataset ?? ''
  if (panel === 'quality') openQuality(batch)
}

function openQuality(batchId: number | null = null) {
  qualityBatch.value = batchId
  activePanel.value = 'quality'
}
</script>

<template>
  <OperationsOverview v-if="homePanel==='screen' && managed.length" screen :spaces="managed" :request="request"
    @inspect="inspect" @close="goHome('overview')" />
  <div v-else class="shell">
    <aside class="sidebar">
      <a class="brand" href="/" @click.prevent="goHome('overview')">
        <span class="brand-symbol" aria-hidden="true"></span>
        <span>数据中台</span>
      </a>
      <nav aria-label="主导航">
        <a v-if="managed.length" class="nav-item" href="/" :aria-current="overviewVisible ? 'page' : undefined" @click.prevent="goHome('overview')">
          <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="#a6e7cf" stroke-width="1.5" aria-hidden="true"><path d="M1 14h14M3 11V6m5 5V1m5 10V4"/></svg>
          运行总览
        </a>
        <a v-if="managed.length" class="nav-item" href="/" @click.prevent="goHome('screen')">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#a6e7cf" stroke-width="1.7" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M12 17v4m-5 0h10M5 12l4-4 4 3 5-5"/></svg>
          监控大屏
        </a>
        <a v-if="managed.length" class="nav-item" href="/" :aria-current="showSources ? 'page' : undefined" @click.prevent="goHome('sources')">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#a6e7cf" stroke-width="1.6" aria-hidden="true"><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5M3 12a9 3 0 0 0 18 0"/></svg>
          数据源管理
        </a>
        <a v-if="managed.length" class="nav-item" href="/" :aria-current="homePanel === 'flow' ? 'page' : undefined" @click.prevent="goHome('flow')">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#a6e7cf" stroke-width="1.7" aria-hidden="true"><path d="M2 9h6v6H2zM16 3h6v6h-6zM16 15h6v6h-6zM8 12h4M16 6h-4v12h4"/></svg>
          任务编排
        </a>
        <a v-if="admins.length" class="nav-item" href="/" :aria-current="showAccess ? 'page' : undefined" @click.prevent="goHome('access')">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#a6e7cf" stroke-width="1.6" aria-hidden="true"><path d="M12 2 3 6v5q0 7 9 11 9-4 9-11V6ZM8 12l3 3 5-6"/></svg>
          用户权限
        </a>
        <a v-if="querySpaces.length" class="nav-item" href="/" :aria-current="homePanel === 'sql' ? 'page' : undefined" @click.prevent="goHome('sql')">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#a6e7cf" stroke-width="1.7" aria-hidden="true"><path d="m8 6-6 6 6 6m8-12 6 6-6 6M14 3l-4 18"/></svg>
          SQL 工作台
        </a>
        <a class="nav-item" href="/" :aria-current="!selectedWorkspace && (homePanel === 'spaces' || (homePanel === 'overview' && !managed.length)) ? 'page' : undefined" @click.prevent="goHome()">
          <span class="grid-symbol" aria-hidden="true"></span>工作空间
        </a>
        <a class="nav-item documentation" href="https://github.com/942740052/enterprise-data-platform/blob/main/docs/05-系统联动指南.md"
          target="_blank" rel="noopener noreferrer">
          联动指南<span aria-hidden="true">↗</span>
        </a>
      </nav>
    </aside>
    <div class="body">
      <header class="topbar">
        <nav class="breadcrumb" aria-label="当前位置">
          <a v-if="selectedWorkspace" href="/" @click.prevent="goHome()">工作空间</a>
          <span v-else>平台控制台</span>
          <template v-if="selectedWorkspace">
            <span aria-hidden="true">/</span>
            <span aria-current="page">{{ selectedWorkspace.name }}</span>
          </template>
        </nav>
        <div v-if="state === 'ready'" class="session">
          <span class="account"><span class="account-mark" aria-hidden="true">{{ username.slice(0, 1).toUpperCase() }}</span>{{ username }}</span>
          <button class="secondary" @click="beginSession('logout')">退出登录</button>
        </div>
      </header>
      <main>
        <div v-if="selectedWorkspace" class="workspace-heading">
          <div>
            <h1>{{ selectedWorkspace.name }}</h1>
            <p class="intro">{{ selectedWorkspace.description }}</p>
          </div>
          <button class="secondary" @click="goHome()">返回工作空间</button>
        </div>
        <div v-else-if="homePanel === 'spaces' || (homePanel === 'overview' && !managed.length)" class="workspace-hero">
          <h1>工作空间</h1>
          <p class="intro">选择业务域，查看已授权的指标与发布数据。</p>
        </div>

        <p v-if="state === 'loading'" class="notice" role="status">正在连接账户服务…</p>
        <section v-else-if="state === 'signed-out'" class="notice">
          <h2>登录后查看</h2>
          <button class="primary" @click="beginSession('login')">登录数据中台</button>
        </section>
        <section v-else-if="state === 'failed'" class="notice" role="alert">
          <h2>暂时无法加载工作空间</h2>
          <button class="secondary" @click="refreshPage">刷新页面</button>
        </section>
        <p v-else-if="workspaces.length === 0" class="notice" role="status">
          当前账号还没有工作空间权限，请联系空间管理员。
        </p>
        <TaskFlow v-else-if="homePanel === 'flow' && managed.length" :spaces="managed" :request="request" @inspect="inspect" />
        <SqlWorkbench v-else-if="homePanel === 'sql' && querySpaces.length" :spaces="querySpaces" :request="request" />
        <AccessCenter v-else-if="showAccess && admins.length" :spaces="admins" :request="request" />
        <SourceCenter v-else-if="showSources && managed.length" :spaces="managed" :request="request" @inspect="inspect" />
        <template v-else-if="selectedWorkspace">
          <nav v-if="selectedWorkspace.canViewPipelineRuns" class="workspace-panels" aria-label="工作空间页面">
            <button type="button" :aria-pressed="activePanel === 'metrics'" @click="activePanel = 'metrics'">指标看板</button>
            <button type="button" :aria-pressed="activePanel === 'assets'" @click="focusedDataset = ''; activePanel = 'assets'">资产目录</button>
            <button type="button" :aria-pressed="activePanel === 'quality'" @click="openQuality()">质量中心</button>
            <button type="button" :aria-pressed="activePanel === 'runs'" @click="focusedBatch = undefined; activePanel = 'runs'">批次运维</button>
            <button v-if="selectedWorkspace.canManageReleases" type="button"
              :aria-pressed="activePanel === 'releases'" @click="activePanel = 'releases'">发布管理</button>
          </nav>
          <AssetCatalog v-if="activePanel === 'assets' && selectedWorkspace.canViewPipelineRuns"
            :key="selectedWorkspace.slug + focusedDataset" :initial-search="focusedDataset" :workspace-id="selectedWorkspace.slug" :request="request" @quality="openQuality" />
          <PipelineHistory v-else-if="activePanel === 'runs' && selectedWorkspace.canViewPipelineRuns"
            :key="selectedWorkspace.slug + (focusedBatch ?? '')" :batch-id="focusedBatch" :workspace-id="selectedWorkspace.slug" :request="request" @quality="openQuality" @all="focusedBatch = undefined" />
          <QualityCenter v-else-if="activePanel === 'quality' && selectedWorkspace.canViewPipelineRuns"
            :key="selectedWorkspace.slug + (qualityBatch ?? '')" :workspace-id="selectedWorkspace.slug"
            :batch-id="qualityBatch" :request="request" @all="openQuality()" />
          <ReleaseCenter v-else-if="activePanel === 'releases' && selectedWorkspace.canManageReleases"
            :key="selectedWorkspace.slug" :workspace-id="selectedWorkspace.slug" :request="request" @quality="openQuality" />
          <MetricDashboard v-else :key="selectedWorkspace.slug"
            :workspace-id="selectedWorkspace.slug" :request="request" />
        </template>
        <template v-else>
        <OperationsOverview v-if="overviewVisible" :spaces="managed" :request="request" @inspect="inspect" />
        <ul class="workspace-grid" aria-label="已授权工作空间">
          <li v-for="workspace in workspaces" :key="workspace.slug" class="workspace">
            <div class="workspace-top">
              <span class="workspace-mark" aria-hidden="true"><span></span><span></span><span></span></span>
              <code>{{ workspace.slug }}</code>
            </div>
            <h2>{{ workspace.name }}</h2>
            <p>{{ workspace.description }}</p>
            <button class="workspace-action" @click="openWorkspace(workspace)">查看指标<span aria-hidden="true">→</span></button>
          </li>
        </ul>
        </template>
      </main>
    </div>
  </div>
</template>
