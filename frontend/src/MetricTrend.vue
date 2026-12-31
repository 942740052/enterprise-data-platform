<script setup lang="ts">
import { BarChart } from 'echarts/charts'
import { GridComponent, TooltipComponent } from 'echarts/components'
import { init, use } from 'echarts/core'
import type { EChartsType } from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { onMounted, onUnmounted, ref, watch } from 'vue'

const props = defineProps<{
  name: string
  unit: string
  points: { date: string; value: number | null }[]
}>()

use([BarChart, CanvasRenderer, GridComponent, TooltipComponent])

const host = ref<HTMLDivElement>()
let chart: EChartsType | undefined
let resizeObserver: ResizeObserver | undefined

function draw() {
  chart?.setOption({
    animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
    animationDuration: 220,
    grid: { left: 11, right: 16, top: 12, bottom: 13, containLabel: true },
    tooltip: {
      trigger: 'axis',
      confine: true,
      renderMode: 'richText',
      axisPointer: { type: 'shadow', shadowStyle: { color: 'rgba(42, 105, 218, 0.06)' } },
      valueFormatter: (value: unknown) => typeof value === 'number'
        ? props.unit === 'CNY' ? `¥${value.toFixed(2)}` : `${value} ${props.unit}`
        : '无覆盖',
    },
    xAxis: {
      type: 'category',
      data: props.points.map((point) => point.date),
      axisLabel: { color: '#5e7087', hideOverlap: true, formatter: (date: string) => date.slice(5) },
      axisLine: { lineStyle: { color: '#dce4ee' }, onZero: false },
      axisTick: { show: false },
    },
    yAxis: {
      type: 'value',
      minInterval: props.unit === '单' ? 1 : 0.01,
      axisLabel: { color: '#5e7087', formatter: props.unit === 'CNY' ? '¥{value}' : '{value}' },
      splitLine: { lineStyle: { color: '#e4ebf4', type: 'dashed' } },
    },
    series: [{
      name: props.name,
      type: 'bar',
      barMaxWidth: 54,
      data: props.points.map(({ value }) => ({
        value: value ?? '-',
        itemStyle: value !== null && value < 0
          ? { color: '#d65751', borderRadius: [0, 0, 5, 5] }
          : {
              color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
                colorStops: [{ offset: 0, color: '#296bef' }, { offset: 1, color: '#669eff' }] },
              borderRadius: [5, 5, 0, 0],
            },
      })),
    }],
  })
}

onMounted(() => {
  if (!host.value) return
  chart = init(host.value)
  draw()
  resizeObserver = new ResizeObserver(() => chart?.resize())
  resizeObserver.observe(host.value)
})

watch(() => [props.name, props.unit, props.points], draw)

onUnmounted(() => {
  resizeObserver?.disconnect()
  chart?.dispose()
})
</script>

<template>
  <div ref="host" class="trend-chart" role="img" :aria-label="`${name}的按日趋势，精确数值见按日明细表`"></div>
</template>
