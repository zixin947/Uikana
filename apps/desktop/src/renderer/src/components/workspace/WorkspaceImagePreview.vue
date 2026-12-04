<script setup lang="ts">
import { ImageOff, LoaderCircle, Maximize2, Minus, Plus } from '@lucide/vue'
import { ref, watch } from 'vue'

const props = defineProps<{
  path: string
  sourceUrl: string
  loading: boolean
  error: string
}>()
const naturalWidth = ref(0)
const decodeError = ref('')
const stage = ref<HTMLElement | null>(null)
const panning = ref(false)
let panStart = { x: 0, y: 0, left: 0, top: 0 }
function loaded(event: Event): void {
  naturalWidth.value = (event.target as HTMLImageElement).naturalWidth
}
function startPan(event: PointerEvent): void {
  if (event.button !== 0 || fit.value || !stage.value) return
  panning.value = true
  panStart = {
    x: event.clientX,
    y: event.clientY,
    left: stage.value.scrollLeft,
    top: stage.value.scrollTop
  }
  stage.value.setPointerCapture(event.pointerId)
  event.preventDefault()
}
function movePan(event: PointerEvent): void {
  if (!panning.value || !stage.value) return
  stage.value.scrollLeft = panStart.left + panStart.x - event.clientX
  stage.value.scrollTop = panStart.top + panStart.y - event.clientY
}
const scale = ref(1)
const fit = ref(true)

watch(
  () => props.path,
  () => {
    scale.value = 1
    fit.value = true
    naturalWidth.value = 0
    decodeError.value = ''
  }
)

function zoom(delta: number): void {
  fit.value = false
  scale.value = Math.min(4, Math.max(0.25, Number((scale.value + delta).toFixed(2))))
}

function resetZoom(): void {
  fit.value = false
  scale.value = 1
}
</script>

<template>
  <section class="media-preview">
    <div class="media-toolbar">
      <button type="button" title="缩小" @click="zoom(-0.25)"><Minus :size="15" /></button>
      <span>{{ Math.round(scale * 100) }}%</span>
      <button type="button" title="放大" @click="zoom(0.25)"><Plus :size="15" /></button>
      <button type="button" title="适应窗口" @click="fit = true"><Maximize2 :size="15" /></button>
      <button type="button" title="原始比例" @click="resetZoom">100%</button>
    </div>
    <div v-if="loading" class="media-state">
      <LoaderCircle class="spin" :size="24" />正在加载图片
    </div>
    <div v-else-if="error || decodeError" class="media-state danger">
      <ImageOff :size="24" />{{ error || decodeError }}
    </div>
    <div
      v-else
      ref="stage"
      class="image-stage"
      :class="{ pannable: !fit, panning }"
      @pointerdown="startPan"
      @pointermove="movePan"
      @pointerup="panning = false"
      @pointercancel="panning = false"
      @lostpointercapture="panning = false"
    >
      <img
        v-if="sourceUrl"
        :src="sourceUrl"
        :alt="path"
        :class="{ fit }"
        :style="fit ? undefined : { width: `${naturalWidth * scale}px` }"
        draggable="false"
        @load="loaded"
        @error="decodeError = '图片解码失败，请刷新文件后重试。'"
      />
    </div>
  </section>
</template>

<style scoped>
.media-preview {
  display: grid;
  min-height: 0;
  height: 100%;
  grid-template-rows: auto minmax(0, 1fr);
  background: var(--ui-bg);
}
.media-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 10px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-muted);
  font-size: 12px;
}
.media-toolbar button {
  display: grid;
  min-width: 28px;
  height: 28px;
  padding: 0 7px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.16);
  border-radius: 6px;
  background: var(--ui-bg);
  color: var(--ui-text);
  place-items: safe center;
}
.image-stage {
  display: grid;
  min-height: 0;
  overflow: auto;
  padding: 18px;
  place-items: safe center;
}
.image-stage img {
  display: block;
  max-width: none;
  height: auto;
  box-shadow: 0 12px 36px rgba(0, 0, 0, 0.28);
}
.image-stage img.fit {
  max-width: 100%;
  max-height: 100%;
  width: auto;
  height: auto;
}
.media-state {
  display: grid;
  align-content: center;
  justify-items: center;
  gap: 10px;
  color: var(--ui-muted);
}
.media-state.danger {
  color: var(--ui-danger);
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.pannable {
  cursor: grab;
  touch-action: none;
}
.panning {
  cursor: grabbing;
}
</style>
