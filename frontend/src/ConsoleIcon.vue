<script setup lang="ts">
const icons = {
  overview: 'M4 3h6v8H3V4a1 1 0 0 1 1-1ZM14 3h6a1 1 0 0 1 1 1v3h-7ZM3 15h7v6H4a1 1 0 0 1-1-1ZM14 11h7v9a1 1 0 0 1-1 1h-6Z',
  screen: 'M3 4h18v13H3zM8 21h8M12 17v4M6 12l4-4 4 4 4-4',
  sources: 'M3 6a9 3.5 0 1 0 18 0a9 3.5 0 1 0-18 0M3 6v12a9 3.5 0 0 0 18 0V6M3 12a9 3.5 0 0 0 18 0',
  flow: 'M2 9h6v6H2zM16 3h6v6h-6zM16 15h6v6h-6zM8 12h4M16 6h-4v12h4',
  access: 'M12 2 3 6v5q0 7 9 11 9-4 9-11V6ZM8 12l3 3 5-6',
  sql: 'm8 6-6 6 6 6m8-12 6 6-6 6M14 3l-4 18',
  spaces: 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
  reports: 'M3 3h18v18H3zM7 16v-5m5 5V7m5 9v-3',
  shared: 'M9 11l6-4M9 13l6 4M3 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0M15 6a3 3 0 1 0 6 0 3 3 0 1 0-6 0M15 18a3 3 0 1 0 6 0 3 3 0 1 0-6 0',
  alerts: 'M12 3a7 7 0 0 0-7 7v3l-2 4h18l-2-4v-3a7 7 0 0 0-7-7ZM9 20a4 4 0 0 0 6 0M12 1v2',
  search: 'M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0Zm-2 6 6 6',
  help: 'M12 6v15M2 4q6-2 10 1 4-3 10-1v15q-6-2-10 1-4-3-10-1Z',
  arrow: 'M4 12h16m-6-6 6 6-6 6',
  external: 'M5 19 19 5M6 5h13v13',
  expand: 'M2 4h20v16H2zM9 4v16m5-11 3 3-3 3',
  collapse: 'M2 4h20v16H2zM9 4v16m8-11-3 3 3 3',
  exit: 'M10 4H4v16h6m-2-8h13m-5-5 5 5-5 5',
  next: 'm9 6 6 6-6 6',
  close: 'm6 6 12 12M18 6 6 18',
  refresh: 'M20 10A8 8 0 1 0 19 16M20 4v6h-6',
  branch: 'M4 5v7h15m-4-4 4 4-4 4',
  clock: 'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM12 6v6l4 2',
  warning: 'M10 4Q12 1 14 4l8 14q1 3-2 3H4q-3 0-2-3ZM12 9v5m0 3v.3',
  ok: 'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM7.5 12l3 3 6-6',
  trend: 'M3 17l6-7 5 4 7-9',
  lock: 'M4 10h16v11H4ZM7 10V7a5 5 0 0 1 10 0v3M12 14v3',
}
defineProps<{ name: keyof typeof icons }>()
</script>

<template>
  <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
    <path :d="icons[name]" />
  </svg>
</template>
