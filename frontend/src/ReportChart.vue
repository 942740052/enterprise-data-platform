<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { init, use, type EChartsType } from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'

use([BarChart, LineChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer])
const props = defineProps<{
  labels: string[]
  columns: string[]
  values: (string | null)[][]
  kind: 'BAR' | 'LINE'
}>()
const host = ref<HTMLElement>()
let chart: EChartsType | undefined
let observer: ResizeObserver | undefined

function redraw() {
  const bar = props.kind === 'BAR'
  chart?.setOption({
    animation: !window.matchMedia('(prefers-reduced-motion: reduce)').matches,
    animationDuration: 200,
    color: ['#3268da', '#00988b', '#9155cf', '#d4871d'],
    grid: { top: 44, left: 10, right: 15, bottom: 12, containLabel: true },
    legend: { type: 'scroll', top: 2, left: 2, right: 4, icon: 'roundRect', itemWidth: 12, itemHeight: 8, textStyle: { color: '#445a78' } },
    tooltip: {
      renderMode: 'richText', trigger: 'axis', confine: true,
      axisPointer: { type: bar ? 'shadow' : 'line', shadowStyle: { color: 'rgba(49, 101, 213, .05)' } },
    },
    xAxis: {
      type: 'category', data: props.labels, axisLabel: {
        hideOverlap: true, color: '#546887', formatter: (label: string) => label.length > 13 ? label.slice(0, 12) + '…' : label,
      },
      axisTick: { show: false }, axisLine: { lineStyle: { color: '#ced8e6' } },
    },
    yAxis: {
      type: 'value', axisLabel: { color: '#546887' }, splitLine: { lineStyle: { color: '#e5ebf2', type: 'dashed' } },
    },
    series: props.columns.map((name, i) => ({
      type: bar ? 'bar' : 'line', name, symbolSize: 7, barMaxWidth: 46,
      itemStyle: { borderRadius: [5, 5, 0, 0] },
      data: props.values.map((row) => {
        const value = row[i]
        return value != null && Number.isFinite(Number(value)) ? Number(value) : '-'
      }),
    })),
  }, { notMerge: true })
}
onMounted(() => {
  if (!host.value) return
  chart = init(host.value)
  redraw()
  observer = new ResizeObserver(() => chart?.resize())
  observer.observe(host.value)
})
watch(() => [props.kind, props.labels, props.columns, props.values], redraw)
onUnmounted(() => { observer?.disconnect(); chart?.dispose() })
</script>

<template>
  <div ref="host" role="img" :aria-label="(kind === 'BAR' ? '柱状图' : '折线图') + '，精确值见下方明细表'" style="height:285px;min-width:0;overflow:clip" />
</template>
