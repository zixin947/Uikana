<script setup lang="ts">
import { AlertTriangle, ChevronLeft, ChevronRight, LoaderCircle, Minus, Plus } from '@lucide/vue'
import {
  GlobalWorkerOptions,
  getDocument,
  type PDFDocumentLoadingTask,
  type PDFDocumentProxy,
  type RenderTask
} from 'pdfjs-dist'
import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

GlobalWorkerOptions.workerSrc = pdfWorkerUrl

const props = defineProps<{
  sourceUrl: string
  loading: boolean
  error: string
}>()
const canvas = ref<HTMLCanvasElement | null>(null)
const localLoading = ref(false)
const pageRendering = ref(false)
const localError = ref('')
const pageNumber = ref(1)
const pageCount = ref(0)
const scale = ref(1.1)
let documentProxy: PDFDocumentProxy | null = null
let loadingTask: PDFDocumentLoadingTask | null = null
let renderTask: RenderTask | null = null
let generation = 0
let renderGeneration = 0

watch(() => props.sourceUrl, loadPdf, { immediate: true })
watch([pageNumber, scale], renderPage)
onBeforeUnmount(dispose)

async function loadPdf(): Promise<void> {
  disposeDocument()
  localError.value = ''
  pageNumber.value = 1
  pageCount.value = 0
  scale.value = 1.1
  if (!props.sourceUrl) return
  const current = ++generation
  localLoading.value = true
  try {
    const task = getDocument(props.sourceUrl)
    loadingTask = task
    const candidate = await task.promise
    if (current !== generation || loadingTask !== task) {
      await candidate.destroy()
      return
    }
    loadingTask = null
    documentProxy = candidate
    pageCount.value = candidate.numPages
    localLoading.value = false
    await nextTick()
    if (current !== generation || candidate !== documentProxy) return
    await renderPage()
  } catch (cause) {
    if (current === generation) {
      localError.value = cause instanceof Error ? cause.message : 'PDF 预览失败。'
    }
  } finally {
    if (current === generation) localLoading.value = false
  }
}

async function renderPage(): Promise<void> {
  const pdf = documentProxy
  const target = canvas.value
  if (!pdf || !target || localError.value) return
  const owner = generation
  const renderOwner = ++renderGeneration
  pageRendering.value = true
  renderTask?.cancel()
  let currentTask: RenderTask | null = null
  try {
    const page = await pdf.getPage(pageNumber.value)
    if (owner !== generation || renderOwner !== renderGeneration || pdf !== documentProxy) return
    const viewport = page.getViewport({ scale: scale.value })
    const ratio = Math.min(window.devicePixelRatio || 1, 2)
    target.width = Math.ceil(viewport.width * ratio)
    target.height = Math.ceil(viewport.height * ratio)
    target.style.width = `${viewport.width}px`
    target.style.height = `${viewport.height}px`
    const context = target.getContext('2d')
    if (!context) throw new Error('无法创建 PDF 画布。')
    currentTask = page.render({
      canvas: target,
      canvasContext: context,
      viewport,
      transform: ratio === 1 ? undefined : [ratio, 0, 0, ratio, 0, 0]
    })
    renderTask = currentTask
    await currentTask.promise
  } catch (cause) {
    if (
      owner === generation &&
      renderOwner === renderGeneration &&
      pdf === documentProxy &&
      !(cause instanceof Error && cause.name === 'RenderingCancelledException')
    ) {
      localError.value = cause instanceof Error ? cause.message : 'PDF 页面渲染失败。'
    }
  } finally {
    if (renderTask === currentTask) renderTask = null
    if (renderOwner === renderGeneration) pageRendering.value = false
  }
}

function changeScale(delta: number): void {
  scale.value = Math.min(3, Math.max(0.5, Number((scale.value + delta).toFixed(2))))
}

function disposeDocument(): void {
  generation += 1
  renderGeneration += 1
  pageRendering.value = false
  void loadingTask?.destroy()
  loadingTask = null
  renderTask?.cancel()
  renderTask = null
  void documentProxy?.destroy()
  documentProxy = null
}

function dispose(): void {
  disposeDocument()
}
</script>

<template>
  <section class="pdf-preview">
    <div class="pdf-toolbar">
      <button type="button" title="上一页" :disabled="pageNumber <= 1" @click="pageNumber--">
        <ChevronLeft :size="16" />
      </button>
      <span>{{ pageNumber }} / {{ pageCount || '—' }}</span>
      <button
        type="button"
        title="下一页"
        :disabled="pageNumber >= pageCount"
        @click="pageNumber++"
      >
        <ChevronRight :size="16" />
      </button>
      <i />
      <button type="button" title="缩小" @click="changeScale(-0.15)"><Minus :size="15" /></button>
      <span>{{ Math.round(scale * 100) }}%</span>
      <button type="button" title="放大" @click="changeScale(0.15)"><Plus :size="15" /></button>
    </div>
    <div v-if="loading || localLoading" class="pdf-state">
      <LoaderCircle class="spin" :size="24" />正在解析 PDF
    </div>
    <div v-else-if="error || localError" class="pdf-state danger">
      <AlertTriangle :size="24" />{{ error || localError }}
    </div>
    <div v-else class="pdf-stage" :aria-busy="pageRendering">
      <div v-if="pageRendering" class="page-progress" role="status">
        <LoaderCircle class="spin" :size="14" />正在绘制第 {{ pageNumber }} 页…
      </div>
      <canvas ref="canvas" />
    </div>
  </section>
</template>

<style scoped>
.pdf-stage {
  position: relative;
}
.page-progress {
  position: sticky;
  top: 8px;
  display: flex;
  align-items: center;
  gap: 6px;
  width: fit-content;
  padding: 6px 10px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-elevated);
  color: var(--ui-muted);
  font-size: 11px;
  z-index: 1;
}
.pdf-preview {
  display: grid;
  min-height: 0;
  height: 100%;
  grid-template-rows: auto minmax(0, 1fr);
  background: var(--ui-bg);
}
.pdf-toolbar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 10px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-muted);
  font-size: 12px;
}
.pdf-toolbar i {
  flex: 1;
}
.pdf-toolbar button {
  display: grid;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.16);
  border-radius: 6px;
  background: var(--ui-bg);
  color: var(--ui-text);
  place-items: center;
}
.pdf-toolbar button:disabled {
  opacity: 0.35;
}
.pdf-stage {
  min-height: 0;
  overflow: auto;
  padding: 18px;
  text-align: center;
}
.pdf-stage canvas {
  display: inline-block;
  background: #ffffff;
  box-shadow: 0 12px 36px rgba(0, 0, 0, 0.35);
}
.pdf-state {
  display: grid;
  align-content: center;
  justify-items: center;
  gap: 10px;
  color: var(--ui-muted);
}
.pdf-state.danger {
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
