<script setup lang="ts">
import ConsoleIcon from './ConsoleIcon.vue'

defineProps<{ state: 'loading' | 'signed-out' | 'failed' | 'expired', busy: boolean }>()
defineEmits<{ login: [], reload: [] }>()
</script>

<template>
  <main class="gate">
    <div class="gate-wrap">
      <div class="identity"><span class="brand-symbol" aria-hidden="true"></span>数据中台</div>
      <section class="visual" aria-label="数据中台简介">
        <div class="gate-copy">
          <h1>企业数据工作台</h1>
          <p>连接业务数据，跟踪任务运行，查看指标与报表。</p>
        </div>
        <svg class="diagram" viewBox="0 0 680 410" aria-hidden="true">
          <defs>
            <linearGradient id="plane" x2="1" y2="1">
              <stop stop-color="#80d7ff" stop-opacity=".55" /><stop offset=".57" stop-color="#335ff7" stop-opacity=".65" /><stop offset="1" stop-color="#18aaff" stop-opacity=".82" />
            </linearGradient>
            <linearGradient id="edge">
              <stop stop-color="#69caff" /><stop offset=".49" stop-color="#3863fa" /><stop offset=".5" stop-color="#2246b0" /><stop offset="1" stop-color="#1997fd" />
            </linearGradient>
            <pattern id="mesh" patternUnits="userSpaceOnUse" width="70" height="36">
              <path d="M0 0 70 36M0 36 70 0" stroke="#8dbdff" opacity=".18" stroke-width=".8" />
            </pattern>
            <radialGradient id="halo">
              <stop stop-color="white" offset=".4" /><stop stop-color="white" stop-opacity="0" offset="1" />
            </radialGradient>
            <mask id="vignette"><ellipse cx="342" cy="221" rx="340" ry="202" fill="url(#halo)" /></mask>
            <g id="slab" stroke-linejoin="round">
              <path d="M-152 0v20q0 5 8 9L-12 96q12 6 24 0l132-67q8-4 8-9V0L0 70Z" fill="url(#edge)" stroke="#64c2ff" />
              <path d="M-144-9-12-76q12-6 24 0l132 67q16 9 0 18L12 76q-12 6-24 0L-144 9q-16-9 0-18Z" fill="url(#plane)" stroke="#a4e3ff" stroke-width="1.6" />
              <path d="M-143 18-15 84q15 8 30 0l128-66" fill="none" stroke="#92ecff" stroke-width="2" opacity=".8" />
            </g>
          </defs>
          <rect width="680" height="410" fill="url(#mesh)" mask="url(#vignette)" />
          <g stroke="#65c9ff" fill="none" stroke-width="1.5">
            <path d="M62 235l65-33 132 67M441 245l93-48 87 45M114 303l53-27 100 52 56-28M544 319l-72-37-112 58" />
            <path d="M70 125l114 59 86-44M442 138l71 37 91-47" opacity=".55" stroke-dasharray="5 5" />
          </g>
          <g fill="#87edff" stroke="#56c3ff" stroke-width="8" stroke-opacity=".18">
            <circle v-for="([cx,cy],i) in [[62,235],[127,202],[621,242],[534,197],[114,303],[544,319],[70,125],[604,128]]" :key="i" :cx="cx" :cy="cy" r="4" />
          </g>
          <use href="#slab" x="335" y="225" opacity=".63" />
          <use href="#slab" x="335" y="167" opacity=".88" />
          <use href="#slab" x="335" y="109" />
          <g transform="translate(335 109) scale(1 .52) rotate(-45)" fill="#ebfbff">
            <rect x="-48" y="-7" width="23" height="56" rx="5" /><rect x="-11" y="-57" width="23" height="106" rx="5" /><rect x="26" y="-29" width="23" height="78" rx="5" />
          </g>
        </svg>
      </section>
      <section class="entry">
        <div class="gate-icon"><ConsoleIcon :name="state === 'failed' ? 'warning' : 'lock'" /></div>
        <p v-if="state==='loading'" role="status" class="gate-status">正在连接身份服务…</p>
        <template v-else-if="state==='failed'">
          <h2>暂时无法连接</h2>
          <p role="alert">请检查网络连接，或联系管理员确认身份服务与平台状态。</p>
          <button class="primary" @click="$emit('reload')"><ConsoleIcon name="refresh" />重新加载</button>
        </template>
        <template v-else>
          <h2>{{ state === 'expired' ? '登录已过期' : '欢迎登录' }}</h2>
          <p>{{ state === 'expired' ? '请重新登录，以继续访问当前页面。' : '使用企业统一身份账号，进入已授权的工作空间。' }}</p>
          <button class="primary" :disabled="busy" @click="$emit('login')">
            {{ busy ? '正在跳转…' : '登录数据中台' }}<ConsoleIcon name="arrow" />
          </button>
          <small>需要开通账号或申请权限，请联系管理员</small>
        </template>
      </section>
    </div>
  </main>
</template>

<style scoped>
.gate { min-height: 100dvh; max-width: none; display: grid; align-items: center; background: radial-gradient(ellipse at 25% 65%, #174796 0, transparent 55%), linear-gradient(125deg, #0d2142, #091731 80%); color: white; padding: 36px clamp(22px, 6vw, 100px); }
.gate-wrap { position: relative; display: grid; grid-template-columns: 1.35fr 1fr; width: min(1160px, 100%); margin: auto; align-items: center; gap: 6%; padding: 96px 0 26px; }
.identity { position: absolute; left: 4%; top: 6px; display: flex; align-items: center; gap: 12px; font-size: 22px; font-weight: 680; }
.gate-copy { margin-left: 8%; }
h1 { font-weight: 640; letter-spacing: .02em; font-size: clamp(32px, 3.4vw, 48px); }
.gate-copy p { color: #c8dcfa; margin: 16px 0 38px; line-height: 1.75; }
.diagram { display: block; width: 100%; }
.entry { padding: clamp(28px, 4vw, 54px) clamp(24px, 3.7vw, 46px); border-radius: 22px; background: white; color: var(--ink); box-shadow: 0 24px 100px #06142d80; }
.gate-icon { width: 54px; height: 54px; border-radius: 16px; color: var(--accent); background: var(--accent-pale); display: grid; place-items: center; margin-bottom: 26px; }
.gate-icon svg { width: 26px; height: 26px; }
.entry h2 { font-size: 29px; }
.entry p { margin-top: 12px; font-size: 15px; line-height: 1.8; color: var(--muted); }
.entry small { display: block; margin-top: 24px; font-size: 13px; text-align: center; color: var(--muted); }
.entry .primary { display: flex; justify-content: center; align-items: center; width: 100%; gap: 14px; font-size: 16px; margin-top: 36px; padding: 14px; }
@media(max-width:800px) {
  .gate { padding-block: 28px; }
  .gate-wrap { display: flex; flex-direction: column; gap: 24px; max-width: 420px; padding: 0; }
  .identity { position: static; }
  .gate-copy { display: none; }
  .diagram { height: clamp(120px, 26vh, 220px); }
  .entry { width: 100%; }
  .gate-icon { display: none; }
  .entry .primary { margin-top: 22px; }
}
@media(max-width:800px) and (max-height:540px) { .visual { display: none; } }
</style>
