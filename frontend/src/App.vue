<script setup lang="ts">
import Keycloak from 'keycloak-js'
import { onMounted, ref } from 'vue'

interface Workspace {
  slug: string
  name: string
  description: string
}

const identity = new Keycloak({
  url: new URL('/auth', window.location.origin).href,
  realm: 'platform',
  clientId: 'platform-web',
})
const state = ref<'loading' | 'signed-out' | 'ready' | 'failed'>('loading')
const username = ref('')
const workspaces = ref<Workspace[]>([])
const home = new URL('/', window.location.origin).href

async function get<T>(path: string): Promise<T> {
  const response = await fetch(path, {
    headers: { Authorization: `Bearer ${identity.token}` },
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
    await identity.updateToken(30)
    const [session, visibleWorkspaces] = await Promise.all([
      get<{ username: string }>('/api/v1/session'),
      get<Workspace[]>('/api/v1/workspaces'),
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
</script>

<template>
  <div class="shell">
    <aside class="sidebar">
      <div class="brand"><span class="mark" aria-hidden="true"></span>数据中台</div>
      <nav aria-label="主导航">
        <a href="/" aria-current="page">工作空间</a>
      </nav>
    </aside>
    <div class="body">
      <header class="topbar">
        <span>平台控制台</span>
        <div v-if="state === 'ready'" class="session">
          <span>{{ username }}</span>
          <button class="secondary" @click="beginSession('logout')">退出登录</button>
        </div>
      </header>
      <main>
        <h1>工作空间</h1>
        <p class="intro">查看当前账号可访问的企业数据工作空间。</p>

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
        <ul v-else class="workspace-grid" aria-label="已授权工作空间">
          <li v-for="workspace in workspaces" :key="workspace.slug" class="workspace">
            <span class="workspace-mark" aria-hidden="true"></span>
            <h2>{{ workspace.name }}</h2>
            <p>{{ workspace.description }}</p>
            <code>{{ workspace.slug }}</code>
          </li>
        </ul>
      </main>
    </div>
  </div>
</template>
