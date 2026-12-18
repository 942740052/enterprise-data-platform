<script setup lang="ts">
import Keycloak from 'keycloak-js'
import { onMounted, ref } from 'vue'
import MetricDashboard from './MetricDashboard.vue'
import PipelineHistory from './PipelineHistory.vue'
import QualityCenter from './QualityCenter.vue'
import ReleaseCenter from './ReleaseCenter.vue'

interface Workspace {
  slug: string
  name: string
  description: string
  canViewPipelineRuns: boolean
  canManageReleases: boolean
}

const identity = new Keycloak({
  url: new URL('/auth', window.location.origin).href,
  realm: 'platform',
  clientId: 'platform-web',
})
const state = ref<'loading' | 'signed-out' | 'ready' | 'failed'>('loading')
const username = ref('')
const workspaces = ref<Workspace[]>([])
const selectedWorkspace = ref<Workspace | null>(null)
const activePanel = ref<'metrics' | 'runs' | 'quality' | 'releases'>('metrics')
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
  activePanel.value = 'metrics'
  selectedWorkspace.value = workspace
}

function openQuality(batchId: number | null = null) {
  qualityBatch.value = batchId
  activePanel.value = 'quality'
}
</script>

<template>
  <div class="shell">
    <aside class="sidebar">
      <a class="brand" href="/" @click.prevent="selectedWorkspace = null">
        <span class="brand-symbol" aria-hidden="true"></span>
        <span>数据中台</span>
      </a>
      <nav aria-label="主导航">
        <a class="nav-item" href="/" :aria-current="selectedWorkspace ? undefined : 'page'" @click.prevent="selectedWorkspace = null">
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
          <a v-if="selectedWorkspace" href="/" @click.prevent="selectedWorkspace = null">工作空间</a>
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
          <button class="secondary" @click="selectedWorkspace = null">返回工作空间</button>
        </div>
        <div v-else class="workspace-hero">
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
        <template v-else-if="selectedWorkspace">
          <nav v-if="selectedWorkspace.canViewPipelineRuns" class="workspace-panels" aria-label="工作空间页面">
            <button type="button" :aria-pressed="activePanel === 'metrics'" @click="activePanel = 'metrics'">指标看板</button>
            <button type="button" :aria-pressed="activePanel === 'quality'" @click="openQuality()">质量中心</button>
            <button type="button" :aria-pressed="activePanel === 'runs'" @click="activePanel = 'runs'">批次运维</button>
            <button v-if="selectedWorkspace.canManageReleases" type="button"
              :aria-pressed="activePanel === 'releases'" @click="activePanel = 'releases'">发布管理</button>
          </nav>
          <PipelineHistory v-if="activePanel === 'runs' && selectedWorkspace.canViewPipelineRuns"
            :key="selectedWorkspace.slug" :workspace-id="selectedWorkspace.slug" :request="request" @quality="openQuality" />
          <QualityCenter v-else-if="activePanel === 'quality' && selectedWorkspace.canViewPipelineRuns"
            :key="selectedWorkspace.slug + (qualityBatch ?? '')" :workspace-id="selectedWorkspace.slug"
            :batch-id="qualityBatch" :request="request" @all="openQuality()" />
          <ReleaseCenter v-else-if="activePanel === 'releases' && selectedWorkspace.canManageReleases"
            :key="selectedWorkspace.slug" :workspace-id="selectedWorkspace.slug" :request="request" @quality="openQuality" />
          <MetricDashboard v-else :key="selectedWorkspace.slug"
            :workspace-id="selectedWorkspace.slug" :request="request" />
        </template>
        <ul v-else class="workspace-grid" aria-label="已授权工作空间">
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
      </main>
    </div>
  </div>
</template>
