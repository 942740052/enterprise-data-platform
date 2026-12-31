<script setup lang="ts">
import Keycloak from 'keycloak-js'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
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
import AlertCenter from './AlertCenter.vue'
import ReportStudio from './ReportStudio.vue'
import SharedReports from './SharedReports.vue'
import SessionGate from './SessionGate.vue'
import ConsoleIcon from './ConsoleIcon.vue'

interface Workspace {
  slug: string
  name: string
  description: string
  canViewPipelineRuns: boolean
  canManageReleases: boolean
  canManageAccess: boolean
  canQuerySql: boolean
}

const menu = {
  overview: '运行总览', screen: '监控大屏', alerts: '告警中心',
  sources: '数据源管理', flow: '任务编排', sql: 'SQL 工作台',
  spaces: '工作空间', reports: '报表设计', shared: '共享报表', access: '用户权限',
}
const panels = { metrics: '指标看板', assets: '资产目录', quality: '质量中心', runs: '批次运维', releases: '发布管理' }
type Page = keyof typeof menu
type Panel = keyof typeof panels
interface Route {
  page: Page
  space?: string
  view?: Panel
  batch?: number
  dataset?: string
  intake?: boolean
  job?: number
  filter?: string
}
const groups: { title: string, pages: Page[] }[] = [
  { title: '平台运维', pages: ['overview', 'screen', 'alerts'] },
  { title: '数据开发', pages: ['sources', 'flow', 'sql'] },
  { title: '分析与管理', pages: ['spaces', 'reports', 'shared', 'access'] },
]
const identity = new Keycloak({
  url: new URL('/auth', window.location.origin).href,
  realm: 'platform',
  clientId: 'platform-web',
})
const state = ref<'loading' | 'signed-out' | 'ready' | 'failed' | 'expired'>('loading')
const authorizing = ref(false)
const username = ref('')
const workspaces = ref<Workspace[]>([])
const managed = computed(() => workspaces.value.filter(w => w.canViewPipelineRuns))
const querySpaces = computed(() => workspaces.value.filter(w => w.canQuerySql))
const admins = computed(() => workspaces.value.filter(w => w.canManageAccess))
const canIntake = computed(() => managed.value.some(w => w.slug === 'retail' && w.canManageAccess && w.canManageReleases))
const route = ref<Route>({ page: 'overview' })
const selectedWorkspace = computed(() => workspaces.value.find(w => w.slug === route.value.space))
const activePanel = computed(() => route.value.view ?? 'metrics')
const title = computed(() => selectedWorkspace.value ? panels[activePanel.value] :
  route.value.intake ? '数据源接入' : menu[route.value.page])
const collapsed = ref(false)
const home = new URL('/', window.location.origin).href
const main = ref<HTMLElement>()
const sidebar = ref<HTMLElement>()
const visibleGroups = computed(() => groups.map(g => ({ ...g, pages: g.pages.filter(visible) })).filter(g => g.pages.length))
const views = Object.keys(panels) as Panel[]

function visible(page: Page) {
  switch (page) {
    case 'spaces': return true
    case 'reports': return canIntake.value
    case 'shared': return workspaces.value.some(w => w.slug === 'retail')
    case 'access': return admins.value.length > 0
    case 'sql': return querySpaces.value.length > 0
    default: return managed.value.length > 0
  }
}
function tabs(workspace: Workspace) {
  return views.filter(view => view === 'metrics' || (workspace.canViewPipelineRuns &&
    (view !== 'releases' || workspace.canManageReleases)))
}
function href(target: Route) {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(target)) {
    if (value) query.set(key, value === true ? '1' : String(value))
  }
  return '/?' + query
}

function address(): Route {
  const params = new URLSearchParams(location.search)
  const page = params.get('page') as Page
  if (!Object.hasOwn(menu, page) || !visible(page)) {
    return { page: managed.value.length ? 'overview' : 'spaces' }
  }
  const result: Route = { page }
  if (page === 'spaces') {
    const workspace = workspaces.value.find(w => w.slug === params.get('space'))
    if (workspace) {
      result.space = workspace.slug
      const view = params.get('view') as Panel
      result.view = tabs(workspace).includes(view) ? view : 'metrics'
      const batch = Number(params.get('batch'))
      if (['quality', 'runs'].includes(result.view) && Number.isSafeInteger(batch) && batch > 0) result.batch = batch
      if (result.view === 'assets') result.dataset = params.get('dataset')?.slice(0, 120)
    }
  }
  if (page === 'sources' && canIntake.value) result.intake = params.get('intake') === '1'
  if (page === 'reports') {
    const job = Number(params.get('job'))
    if (Number.isSafeInteger(job) && job > 0) result.job = job
  }
  if (page === 'overview' || page === 'screen') {
    result.filter = managed.value.find(w => w.slug === params.get('filter'))?.slug
  }
  return result
}
function restore() {
  if (state.value !== 'ready') return
  palette.value?.close()
  route.value = address()
  history.replaceState(null, '', href(route.value))
}
function navigate(target: Route, replace = false) {
  palette.value?.close()
  const path = href(target)
  if (path !== href(route.value)) {
    if (replace) history.replaceState(null, '', path)
    else history.pushState(null, '', path)
  }
  route.value = target
  if (!replace) {
    window.scrollTo(0, 0)
    nextTick(() => main.value?.focus({ preventScroll: true }))
  }
}
function openLink(event: MouseEvent, target: Route) {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return
  event.preventDefault()
  navigate(target)
}
function inspect(space: string, view: Panel, batch?: number, dataset?: string) {
  const workspace = workspaces.value.find(w => w.slug === space)
  if (workspace && tabs(workspace).includes(view)) navigate({ page: 'spaces', space, view, batch, dataset })
}
function showPanel(view: Panel, batch?: number) {
  if (selectedWorkspace.value) inspect(selectedWorkspace.value.slug, view, batch)
}
function openQuality(batch?: number) {
  showPanel('quality', batch)
}
function toggleSidebar() {
  collapsed.value = !collapsed.value
  try { localStorage.setItem('platform.sidebar', collapsed.value ? 'compact' : 'full') } catch { /* storage disabled */ }
}

const palette = ref<HTMLDialogElement>()
const search = ref<HTMLInputElement>()
const keyword = ref('')
const cursor = ref(0)
const results = computed(() => {
  const destinations: { label: string, group: string, route: Route, aliases?: string }[] = visibleGroups.value.flatMap(group =>
    group.pages.map(page => ({ label: menu[page], group: group.title, route: { page } })))
  if (canIntake.value) destinations.push({ label: '数据源接入', group: '数据开发',
    aliases: 'CSV Excel xlsx PostgreSQL 上传 导入 同步计划', route: { page: 'sources', intake: true } })
  for (const workspace of workspaces.value) {
    for (const view of tabs(workspace)) {
      destinations.push({ label: panels[view], group: workspace.name, route: { page: 'spaces', space: workspace.slug, view } })
    }
  }
  const words = keyword.value.trim().toLowerCase().split(/\s+/)
  return destinations.filter(d => words.every(word =>
    [d.label, d.group, d.aliases, d.route.space, d.route.page, d.route.view].join(' ').toLowerCase().includes(word)))
})
function showSearch() {
  if (state.value !== 'ready' || document.querySelector('dialog[open]')) return
  keyword.value = ''
  cursor.value = 0
  palette.value?.showModal()
  nextTick(() => {
    search.value?.focus()
    document.getElementById('destination-0')?.scrollIntoView({ block: 'nearest' })
  })
}
function move(direction: number) {
  if (!results.value.length) return
  cursor.value = (cursor.value + direction + results.value.length) % results.value.length
  document.getElementById('destination-' + cursor.value)?.scrollIntoView({ block: 'nearest' })
}
function shortcut(event: KeyboardEvent) {
  if (event.key === 'Escape' && palette.value?.open && !event.isComposing) {
    // A search input otherwise consumes the first Escape to clear its text.
    event.preventDefault()
    palette.value.close()
    return
  }
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k' && state.value === 'ready' && route.value.page !== 'screen') {
    event.preventDefault()
    if (palette.value?.open) palette.value.close()
    else showSearch()
  }
}
watch([title, selectedWorkspace, state], () => {
  document.title = state.value === 'ready' ? [title.value, selectedWorkspace.value?.name, '数据中台'].filter(Boolean).join(' · ') : '数据中台'
})
watch(keyword, () => {
  cursor.value = 0
  nextTick(() => palette.value?.querySelector('[role="listbox"]')?.scrollTo(0, 0))
})

function revealNavigation() {
  const nav = sidebar.value?.querySelector('nav')
  const active = nav?.querySelector<HTMLElement>('a[aria-current]')
  if (!active || !nav || !sidebar.value) return
  // Move only the scrolling menu, leaving document position to browser history.
  const item = active.getBoundingClientRect()
  if (nav.scrollWidth > nav.clientWidth) {
    const bounds = nav.getBoundingClientRect()
    if (item.left < bounds.left || item.right > bounds.right)
      nav.scrollLeft += item.left - bounds.left - (bounds.width - item.width) / 2
  } else {
    if (item.top < 0) sidebar.value.scrollTop += item.top - 12
    if (item.bottom > sidebar.value.clientHeight)
      sidebar.value.scrollTop += item.bottom - sidebar.value.clientHeight + 12
  }
}
watch([() => route.value.page, state, collapsed], revealNavigation, { flush: 'post' })

function expire() {
  if (state.value === 'ready' || state.value === 'loading') {
    state.value = 'expired'
    workspaces.value = []
    username.value = ''
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  try {
    await identity.updateToken(30)
  } catch (error) {
    if (!identity.authenticated || identity.isTokenExpired()) expire()
    throw error
  }
  const headers = new Headers(init?.headers)
  headers.set('Authorization', 'Bearer ' + identity.token)
  const response = await fetch(path, { ...init, headers, redirect: 'error', cache: 'no-store' })
  if (response.status === 401) expire()
  if (!response.ok) throw new Error('HTTP ' + response.status)
  return response.json() as Promise<T>
}

onMounted(async () => {
  window.addEventListener('resize', revealNavigation)
  window.addEventListener('popstate', restore)
  window.addEventListener('keydown', shortcut)
  try { collapsed.value = localStorage.getItem('platform.sidebar') === 'compact' } catch { /* storage disabled */ }
  try {
    const authenticated = await identity.init({ onLoad: 'check-sso', checkLoginIframe: false, pkceMethod: 'S256' })
    if (!authenticated) {
      state.value = 'signed-out'
      return
    }
    identity.onAuthLogout = expire
    const [session, visibleWorkspaces] = await Promise.all([
      request<{ username: string }>('/api/v1/session'),
      request<Workspace[]>('/api/v1/workspaces'),
    ])
    username.value = session.username
    workspaces.value = visibleWorkspaces
    state.value = 'ready'
    restore()
  } catch {
    if (state.value !== 'expired') state.value = 'failed'
  }
})
onUnmounted(() => {
  window.removeEventListener('resize', revealNavigation)
  window.removeEventListener('popstate', restore)
  window.removeEventListener('keydown', shortcut)
})

async function beginSession(action: 'login' | 'logout') {
  authorizing.value = true
  try {
    if (action === 'login') await identity.login({ redirectUri: home + location.search, locale: 'zh-CN' })
    else await identity.logout({ redirectUri: home })
  } catch {
    authorizing.value = false
    state.value = 'failed'
  }
}
function refreshPage() {
  window.location.reload()
}
</script>
<template>
  <SessionGate v-if="state !== 'ready'" :state="state" :busy="authorizing"
    @login="beginSession('login')" @reload="refreshPage" />
  <OperationsOverview v-else-if="route.page === 'screen'" screen :spaces="managed" :request="request"
    :initial-scope="route.filter" @scope="navigate({ ...route, filter: $event }, true)"
    @inspect="inspect" @close="navigate({ page: 'overview' })" />
  <div v-else class="shell" :class="{ compact: collapsed }">
    <aside ref="sidebar" class="sidebar">
      <a class="brand" href="/" aria-label="数据中台" @click="openLink($event, { page: managed.length ? 'overview' : 'spaces' })">
        <span class="brand-symbol" aria-hidden="true"></span><span class="nav-text">数据中台</span>
      </a>
      <nav aria-label="主导航">
        <div v-for="group in visibleGroups" :key="group.title" class="nav-group">
          <span class="nav-title">{{ group.title }}</span>
          <a v-for="page in group.pages" :key="page" :href="href({ page })" class="nav-item"
            :aria-label="menu[page]" :title="menu[page]" :aria-current="route.page === page ? 'page' : undefined"
            @click="openLink($event, { page })">
            <ConsoleIcon :name="page" /><span class="nav-text">{{ menu[page] }}</span>
          </a>
        </div>
        <a class="nav-item documentation" href="https://github.com/942740052/enterprise-data-platform/blob/main/docs/05-系统联动指南.md"
          target="_blank" rel="noopener noreferrer" title="联动指南" aria-label="联动指南">
          <ConsoleIcon name="help" /><span class="nav-text">联动指南</span><ConsoleIcon name="external" />
        </a>
      </nav>
    </aside>
    <div class="shell-body">
      <header class="topbar">
        <button class="icon-button toggle" :aria-label="collapsed ? '展开导航' : '折叠导航'" :aria-expanded="!collapsed" @click="toggleSidebar">
          <ConsoleIcon :name="collapsed ? 'expand' : 'collapse'" />
        </button>
        <nav class="breadcrumb" aria-label="面包屑">
          <template v-if="selectedWorkspace || route.intake">
            <a :href="href({page: route.page})" @click="openLink($event, {page: route.page})">{{ menu[route.page] }}</a>
            <template v-if="selectedWorkspace"><ConsoleIcon name="next" /><span>{{ selectedWorkspace.name }}</span></template>
          </template>
          <span v-else>平台控制台</span>
          <ConsoleIcon name="next" /><span aria-current="page">{{ title }}</span>
        </nav>
        <button class="quick-search" aria-label="快速导航" aria-keyshortcuts="Control+K Meta+K" @click="showSearch">
          <ConsoleIcon name="search" /><span>搜索页面、工作空间</span><kbd>Ctrl K</kbd>
        </button>
        <span class="account" :title="username"><span class="account-mark" aria-hidden="true">{{ username.slice(0, 1).toUpperCase() }}</span><span>{{ username }}</span></span>
        <button class="icon-button signout" title="退出登录" aria-label="退出登录" :disabled="authorizing" @click="beginSession('logout')">
          <ConsoleIcon name="exit" />
        </button>
      </header>
      <main ref="main" tabindex="-1">
        <div v-if="selectedWorkspace" class="workspace-heading">
          <div><h1>{{ selectedWorkspace.name }}</h1><p class="intro">{{ selectedWorkspace.description }}</p></div>
          <button class="secondary" @click="navigate({page:'spaces'})">返回工作空间</button>
        </div>
        <div v-else-if="route.page === 'spaces'" class="workspace-hero">
          <h1>工作空间</h1>
          <p class="intro">选择业务域，查看已授权的指标与发布数据。</p>
        </div>
        <p v-if="!workspaces.length" class="notice" role="status">当前账号还没有工作空间权限，请联系空间管理员。</p>
        <TaskFlow v-else-if="route.page === 'flow'" :spaces="managed" :request="request" @inspect="inspect"
          @intake="navigate({page:'sources', intake:true})" />
        <SqlWorkbench v-else-if="route.page === 'sql'" :spaces="querySpaces" :request="request" />
        <AccessCenter v-else-if="route.page === 'access'" :spaces="admins" :request="request" />
        <SharedReports v-else-if="route.page === 'shared'" :request="request" />
        <SourceCenter v-else-if="route.page === 'sources'" :key="String(!!route.intake)" :intake="route.intake"
          @report="navigate({page:'reports', job:$event})"
          :spaces="managed" :request="request" @intake="navigate({page:'sources', intake:$event})" @inspect="inspect" />
        <AlertCenter v-else-if="route.page === 'alerts'" :spaces="managed" :request="request" />
        <ReportStudio v-else-if="route.page === 'reports'" :key="route.job" :initial-job="route.job" :spaces="managed" :request="request"
          @sources="navigate({page:'sources', intake:true})" />
        <template v-else-if="selectedWorkspace">
          <nav v-if="selectedWorkspace.canViewPipelineRuns" class="workspace-panels" aria-label="工作空间页面">
            <button v-for="panel in tabs(selectedWorkspace)" :key="panel" type="button" :aria-pressed="activePanel === panel"
              @click="showPanel(panel)">{{ panels[panel] }}</button>
          </nav>
          <AssetCatalog v-if="activePanel === 'assets'" :key="selectedWorkspace.slug + (route.dataset ?? '')"
            :initial-search="route.dataset ?? ''" :workspace-id="selectedWorkspace.slug" :request="request" @quality="openQuality" />
          <PipelineHistory v-else-if="activePanel === 'runs'" :key="selectedWorkspace.slug + (route.batch ?? '')"
            :batch-id="route.batch" :workspace-id="selectedWorkspace.slug" :request="request" @quality="openQuality" @all="showPanel('runs')" />
          <QualityCenter v-else-if="activePanel === 'quality'" :key="selectedWorkspace.slug + (route.batch ?? '')"
            :workspace-id="selectedWorkspace.slug" :batch-id="route.batch ?? null" :request="request" @all="openQuality()" />
          <ReleaseCenter v-else-if="activePanel === 'releases'" :key="selectedWorkspace.slug"
            :workspace-id="selectedWorkspace.slug" :request="request" @quality="openQuality" />
          <MetricDashboard v-else :key="selectedWorkspace.slug" :workspace-id="selectedWorkspace.slug" :request="request"
            :can-report="canIntake && selectedWorkspace.slug === 'retail'" @reports="navigate({page:'reports'})" />
        </template>
        <template v-else>
          <OperationsOverview v-if="route.page === 'overview'" :spaces="managed" :request="request" :can-intake="canIntake"
            :initial-scope="route.filter" @scope="navigate({ ...route, filter: $event }, true)"
            @inspect="inspect" @open="navigate($event)" />
          <ul class="workspace-grid" aria-label="已授权工作空间">
            <li v-for="workspace in workspaces" :key="workspace.slug" class="workspace">
              <div class="workspace-top">
                <span class="workspace-mark" aria-hidden="true"><ConsoleIcon name="spaces" /></span>
                <h2>{{ workspace.name }}</h2><code>{{ workspace.slug }}</code>
              </div>
              <p>{{ workspace.description }}</p>
              <button class="workspace-action" @click="inspect(workspace.slug, 'metrics')">查看指标<ConsoleIcon name="arrow" /></button>
            </li>
          </ul>
        </template>
      </main>
    </div>
    <dialog ref="palette" class="palette" aria-label="快速导航" @click.self="palette?.close()">
      <div class="palette-input">
        <ConsoleIcon name="search" />
        <input ref="search" v-model="keyword" role="combobox" type="search" aria-label="搜索页面或工作空间"
          placeholder="输入页面名称或工作空间…" autocomplete="off" aria-expanded="true" aria-controls="destinations" aria-autocomplete="list"
          :aria-activedescendant="results.length ? 'destination-' + cursor : undefined" @keydown.down.prevent="move(1)"
          @keydown.up.prevent="move(-1)" @keydown.enter.prevent="!$event.isComposing && results[cursor] && navigate(results[cursor].route)" />
        <button class="icon-button" aria-label="关闭快速导航" @click="palette?.close()"><ConsoleIcon name="close" /></button>
      </div>
      <div id="destinations" role="listbox" aria-label="页面">
        <button v-for="(destination, index) in results" :key="href(destination.route)" :id="'destination-' + index"
          role="option" :aria-selected="index === cursor" tabindex="-1" @mousemove="cursor = index" @click="navigate(destination.route)">
          <ConsoleIcon :name="destination.route.page" />
          <span>{{ destination.label }}</span><small>{{ destination.group }}</small><ConsoleIcon name="arrow" />
        </button>
      </div>
      <p v-if="!results.length" role="status">没有匹配的页面，试试工作空间名称。</p>
      <footer><span><kbd>↑</kbd> <kbd>↓</kbd> 选择</span><span><kbd>Enter</kbd> 打开</span><span><kbd>Esc</kbd> 关闭</span></footer>
    </dialog>
  </div>
</template>
