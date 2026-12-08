<script setup lang="ts">
import { onBeforeUnmount, onMounted, useTemplateRef, watch } from 'vue'
import { useInterfaceStore } from '../../stores/interface'

const ui = useInterfaceStore()
const canvas = useTemplateRef<HTMLCanvasElement>('canvas')
const side = 56
const columns = 20
const center = columns / 2
const spacing = side / columns
const dots = Array.from({ length: columns }, (_, index) => index + 0.5)

let context: CanvasRenderingContext2D | null = null
let observer: IntersectionObserver | undefined
let motionPreference: MediaQueryList | undefined
let inView = false
let color = ''
let scheduledFrame: number | undefined
let previousFrame: number | undefined
let seconds = 0

function draw(time: number): void {
  const ctx = context
  if (!ctx) return
  const size = Math.round(side * window.devicePixelRatio)
  if (size !== ctx.canvas.width || size !== ctx.canvas.height) {
    ctx.canvas.width = size
    ctx.canvas.height = size
    ctx.setTransform(size / side, 0, 0, size / side, 0, 0)
  }
  ctx.clearRect(0, 0, side, side)
  ctx.fillStyle = color

  const firstX = center + 4.6 * Math.cos(0.74 * time + 2)
  const firstY = center + 4.1 * Math.sin(0.61 * time - 1.4)
  const secondX = center + 4.9 * Math.cos(0.52 * time + 0.8)
  const secondY = center + 4.6 * Math.sin(0.83 * time + 0.65)
  const firstWeight = 0.78 + 0.16 * Math.cos(0.91 * time)
  const secondWeight = 0.65 + 0.18 * Math.sin(0.73 * time + 0.2)

  for (const y of dots) {
    for (const x of dots) {
      const first = firstWeight * Math.exp(-((x - firstX) ** 2 + (y - firstY) ** 2) / 20)
      const second = secondWeight * Math.exp(-((x - secondX) ** 2 + (y - secondY) ** 2) / 22)
      const strength = first + second - first * second
      ctx.globalAlpha = 0.12 + 0.68 * strength
      ctx.beginPath()
      ctx.arc(x * spacing, y * spacing, (0.13 + 0.18 * strength) * spacing, 0, 2 * Math.PI)
      ctx.fill()
    }
  }
}

function animate(timestamp: number): void {
  previousFrame ??= timestamp
  const elapsed = timestamp - previousFrame
  if (elapsed >= 1000 / 30) {
    seconds += Math.min(elapsed, 100) / 1000
    draw(seconds)
    previousFrame = timestamp
  }
  scheduledFrame = requestAnimationFrame(animate)
}

function stop(): void {
  if (scheduledFrame !== undefined) cancelAnimationFrame(scheduledFrame)
  scheduledFrame = undefined
  previousFrame = undefined
}

function refresh(): void {
  stop()
  if (!context || document.hidden || !inView) return
  color = getComputedStyle(context.canvas).color
  draw(motionPreference?.matches ? 0 : seconds)
  if (!motionPreference?.matches) scheduledFrame = requestAnimationFrame(animate)
}

watch(() => ui.effectiveTheme, refresh, { flush: 'post' })

onMounted(() => {
  const element = canvas.value
  if (!element) return
  context = element.getContext('2d')
  motionPreference = window.matchMedia('(prefers-reduced-motion: reduce)')
  motionPreference.addEventListener('change', refresh)
  document.addEventListener('visibilitychange', refresh)
  window.addEventListener('resize', refresh)
  observer = new IntersectionObserver(([entry]) => {
    inView = entry.isIntersecting
    refresh()
  })
  observer.observe(element)
})

onBeforeUnmount(() => {
  stop()
  observer?.disconnect()
  motionPreference?.removeEventListener('change', refresh)
  document.removeEventListener('visibilitychange', refresh)
  window.removeEventListener('resize', refresh)
  context = null
})
</script>

<template>
  <div class="dot-grid-loader" role="status">
    <canvas ref="canvas" :style="{ width: `${side}px`, height: `${side}px` }" aria-hidden="true" />
    <span class="loader-label">等待模型回复</span>
  </div>
</template>

<style scoped>
.dot-grid-loader {
  width: fit-content;
  color: var(--ui-text);
}

canvas {
  display: block;
}

.loader-label {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  overflow: hidden;
  clip-path: inset(50%);
  white-space: nowrap;
}
</style>
