<script setup lang="ts">
import {
  AlertTriangle,
  ChevronLeft,
  ChevronRight,
  LoaderCircle,
  Maximize2,
  Minus,
  Plus
} from '@lucide/vue'
import { computed, ref, watch } from 'vue'

const props = defineProps<{
  source: string
  loading: boolean
  error: string
  kind: string
  slideIndex: number
  slideCount: number
  warnings: string[]
}>()
const emit = defineEmits<{ changeSlide: [slide: number] }>()

const scale = ref(1)
const frameLoading = ref(false)
watch(
  () => props.source,
  (source) => {
    frameLoading.value = Boolean(source)
  },
  { immediate: true }
)
const isPptx = computed(() => props.kind === 'pptx')
const frameShellStyle = computed(() => ({
  width: `${scale.value * 100}%`,
  height: `${scale.value * 100}%`,
  marginInline: scale.value < 1 ? 'auto' : '0'
}))
const iframeStyle = computed(() => ({
  width: `${100 / scale.value}%`,
  height: `${100 / scale.value}%`,
  transform: `scale(${scale.value})`,
  transformOrigin: 'top left'
}))

watch(
  () => props.kind,
  () => {
    scale.value = 1
  }
)

function zoom(delta: number): void {
  scale.value = Math.min(2, Math.max(0.5, Number((scale.value + delta).toFixed(2))))
}
</script>

<template>
  <section
    class="office-preview"
    :class="{ pptx: isPptx, 'has-warning': isPptx && warnings.length > 0 }"
  >
    <div v-if="isPptx" class="office-toolbar">
      <button
        type="button"
        title="上一张"
        :disabled="loading || slideIndex <= 1"
        @click="emit('changeSlide', slideIndex - 1)"
      >
        <ChevronLeft :size="15" />
      </button>
      <span>{{ slideIndex }} / {{ slideCount || '—' }}</span>
      <button
        type="button"
        title="下一张"
        :disabled="loading || !slideCount || slideIndex >= slideCount"
        @click="emit('changeSlide', slideIndex + 1)"
      >
        <ChevronRight :size="15" />
      </button>
      <i />
      <button type="button" title="缩小" :disabled="scale <= 0.5" @click="zoom(-0.25)">
        <Minus :size="15" />
      </button>
      <span>{{ Math.round(scale * 100) }}%</span>
      <button type="button" title="放大" :disabled="scale >= 2" @click="zoom(0.25)">
        <Plus :size="15" />
      </button>
      <button type="button" title="适合窗口" @click="scale = 1">
        <Maximize2 :size="15" />
      </button>
    </div>
    <div v-if="isPptx && warnings.length" class="office-warning">
      <AlertTriangle :size="14" />部分复杂元素已简化
    </div>
    <div class="office-stage">
      <div v-if="loading" class="office-state">
        <LoaderCircle class="spin" :size="24" />正在生成安全预览
      </div>
      <div v-else-if="error" class="office-state danger">
        <AlertTriangle :size="24" />{{ error }}
      </div>
      <div
        v-else-if="source"
        class="office-frame-shell"
        :style="frameShellStyle"
        :aria-busy="frameLoading"
      >
        <div v-if="frameLoading" class="frame-progress" role="status">
          <LoaderCircle class="spin" :size="15" />正在显示文档…
        </div>
        <iframe
          :key="source"
          title="Office 文档安全预览"
          sandbox=""
          referrerpolicy="no-referrer"
          :srcdoc="source"
          :style="iframeStyle"
          @load="frameLoading = false"
        />
      </div>
    </div>
  </section>
</template>

<style scoped>
.office-frame-shell {
  position: relative;
}
.frame-progress {
  position: absolute;
  inset: 0;
  z-index: 1;
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 8px;
  color: var(--ui-muted);
  background: var(--ui-bg);
  font-size: 12px;
}
.office-preview {
  display: grid;
  min-height: 0;
  height: 100%;
  grid-template-rows: minmax(0, 1fr);
  background: var(--ui-bg);
}
.office-preview.pptx {
  grid-template-rows: auto minmax(0, 1fr);
}
.office-preview.pptx.has-warning {
  grid-template-rows: auto auto minmax(0, 1fr);
}
.office-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  min-height: 42px;
  padding: 7px 10px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-muted);
  font-size: 12px;
}
.office-toolbar i {
  flex: 1;
}
.office-toolbar button {
  display: grid;
  min-width: 28px;
  height: 28px;
  padding: 0 7px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.16);
  border-radius: 6px;
  background: var(--ui-bg);
  color: var(--ui-text);
  place-items: center;
}
.office-toolbar button:disabled {
  opacity: 0.4;
}
.office-warning {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 12px;
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-accent);
  font-size: 12px;
}
.office-stage {
  position: relative;
  min-height: 0;
  overflow: auto;
}
.office-frame-shell {
  position: relative;
  min-width: 1px;
  min-height: 1px;
}
.office-frame-shell iframe {
  position: absolute;
  inset: 0 auto auto 0;
  display: block;
  border: 0;
  background: var(--ui-bg);
}
.office-state {
  position: absolute;
  inset: 0;
  display: grid;
  align-content: center;
  justify-items: center;
  gap: 10px;
  color: var(--ui-muted);
}
.office-state.danger {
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
</style>
