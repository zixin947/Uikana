<script setup lang="ts">
import {
  AlertTriangle,
  AtSign,
  Columns2,
  Check,
  Copy,
  FileCode2,
  FileImage,
  FileText,
  LoaderCircle,
  Pencil,
  RefreshCw,
  Save,
  X
} from '@lucide/vue'
import ResizeHandle from '../layout/ResizeHandle.vue'
import PinnedPreview from './PinnedPreview.vue'
import { useInterfaceStore } from '../../stores/interface'
import { useChatStore } from '../../stores/chat'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import type { WorkspaceEntry } from '../../stores/workspaceFiles'
import 'highlight.js/styles/github-dark-dimmed.css'
import { computed, defineAsyncComponent, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { storeToRefs } from 'pinia'
import MarkdownRenderer from '../chat/AsyncMarkdown'
import { useWorkspaceFilesStore } from '../../stores/workspaceFiles'
import WorkspaceImagePreview from './WorkspaceImagePreview.vue'
import WorkspaceOfficePreview from './WorkspaceOfficePreview.vue'
import { maxQuoteChars, maxQuotes } from '../../lib/quotedSelection'

const WorkspacePdfPreview = defineAsyncComponent(() => import('./WorkspacePdfPreview.vue'))
const ui = useInterfaceStore()
const chat = useChatStore()
const drafts = useComposerDraftsStore()
const selectedText = ref('')
const referenceNotice = ref('')
// 预览正文中的选区：浮窗和工具栏按钮都把它作为引用加入输入框。
function captureSelection(): void {
  const selection = window.getSelection()
  const element = selection?.anchorNode?.parentElement
  selectedText.value = element?.closest('.workspace-preview [data-quote-source="file"]')
    ? selection?.toString().trim() || ''
    : ''
}
function referencePreview(): void {
  if (!previewEntry.value) return
  if (selectedText.value) {
    const draft = drafts.get(chat.activeConversationId)
    if (selectedText.value.length > maxQuoteChars || draft.quotes.length >= maxQuotes) {
      referenceNotice.value = '选区过大或引用过多，请缩小范围后引用。'
      return
    }
    draft.quotes.push({
      id: crypto.randomUUID(),
      text: selectedText.value,
      source: 'file',
      label: previewEntry.value.path
    })
    referenceNotice.value = '已将选中片段添加到输入框。'
  } else {
    chat.addWorkspaceReference({
      kind: 'file',
      path: previewEntry.value.path,
      name: previewEntry.value.name
    })
    referenceNotice.value = '已将文件引用添加到输入框。'
  }
}
const openedFiles = ref<WorkspaceEntry[]>([])
const pinned = ref<{
  path: string
  content: string
  kind: string
  sourceUrl: string
  html: string
} | null>(null)
const splitRatio = ref(0.5)
let pinGeneration = 0
function clearPinned(): void {
  pinGeneration += 1
  if (pinned.value?.sourceUrl) URL.revokeObjectURL(pinned.value.sourceUrl)
  pinned.value = null
}
async function pinCurrent(): Promise<void> {
  if (!preview.value || isPreviewLoading.value || isPreviewDirty.value) return
  const generation = ++pinGeneration
  const value = {
    path: preview.value.path,
    content: preview.value.content || '',
    kind: preview.value.previewKind,
    sourceUrl: '',
    html: renderHtml.value
  }
  try {
    if (mediaObjectUrl.value) {
      const blob = await (await fetch(mediaObjectUrl.value)).blob()
      if (generation !== pinGeneration) return
      value.sourceUrl = URL.createObjectURL(blob)
    }
    if (generation !== pinGeneration) return
    if (pinned.value?.sourceUrl) URL.revokeObjectURL(pinned.value.sourceUrl)
    pinned.value = value
  } catch {
    pinError.value = '快照读取失败，请刷新文件后重试。'
  }
}
const pinError = ref('')
async function switchFile(entry: WorkspaceEntry): Promise<void> {
  await workspaceFilesStore.selectWorkspaceEntry(entry)
}
function closeTab(path: string): void {
  if (previewEntry.value?.path === path) {
    workspaceFilesStore.closePreview()
    if (isPreviewOpen.value) return
  }
  openedFiles.value = openedFiles.value.filter((item) => item.path !== path)
}
function beginTabDrag(event: DragEvent, path: string): void {
  event.dataTransfer?.setData('application/x-uikana-preview-tab', path)
}
async function dropToCompare(event: DragEvent): Promise<void> {
  const path = event.dataTransfer?.getData('application/x-uikana-preview-tab')
  const entry = openedFiles.value.find((item) => item.path === path)
  if (!entry) return
  const original = previewEntry.value
  await switchFile(entry)
  if (previewEntry.value?.path !== entry.path) return
  await pinCurrent()
  if (original && original.path !== entry.path && previewEntry.value?.path === entry.path)
    await switchFile(original)
}
watch(
  () => [chat.activeConversationId, chat.activeWorkspace.workspacePath],
  () => {
    openedFiles.value = []
    clearPinned()
  }
)

const workspaceFilesStore = useWorkspaceFilesStore()
const {
  isPreviewDirty,
  isPreviewEditable,
  isPreviewLoading,
  isPreviewOpen,
  isMediaLoading,
  isRenderLoading,
  mediaError,
  mediaObjectUrl,
  mutationError,
  pendingOperation,
  preview,
  previewDraft,
  previewEntry,
  previewError,
  renderError,
  renderHtml,
  renderSlideCount,
  renderSlideIndex,
  renderWarnings
} = storeToRefs(workspaceFilesStore)

const MIN_WIDTH = 360
const MAX_WIDTH = 760
const DEFAULT_WIDTH = 520
const STORAGE_KEY = 'uikana-workspace-preview-width'

const width = ref(readStoredWidth())
const isEditing = ref(false)
watch(
  () => previewEntry.value?.path,
  () => {
    selectedText.value = ''
    referenceNotice.value = ''
  }
)
const copied = ref(false)
let copiedTimer: number | null = null
const maximumWidth = computed(() =>
  Math.max(
    MIN_WIDTH,
    Math.min(
      MAX_WIDTH,
      ui.workbenchWidth -
        420 -
        (ui.explorerOpen && ui.explorerDocked ? ui.preferences.explorerWidth : 44)
    )
  )
)
const displayedWidth = computed(() => Math.min(width.value, maximumWidth.value))
const paneWidth = computed(() => (ui.previewDocked ? displayedWidth.value : ui.workbenchWidth))
watch(width, (value) => {
  try {
    localStorage.setItem(STORAGE_KEY, String(value))
  } catch {
    /* 保留当前会话尺寸。 */
  }
})
watch(previewEntry, (entry) => {
  if (entry && !openedFiles.value.some((item) => item.path === entry.path))
    openedFiles.value.push({ ...entry })
})
watch(isPreviewOpen, (opened) => {
  if (!opened) clearPinned()
})

const extension = computed(() => {
  const path = previewEntry.value?.path ?? ''
  const index = path.lastIndexOf('.')
  return index >= 0 ? path.slice(index + 1).toLowerCase() : ''
})
const isMarkdown = computed(() => extension.value === 'md' || extension.value === 'markdown')
const language = computed(() => languageForExtension(extension.value))
const highlighter = shallowRef<typeof import('highlight.js/lib/common').default>()
watch(
  language,
  async (value) => {
    if (!value || highlighter.value) return
    try {
      highlighter.value = (await import('highlight.js/lib/common')).default
    } catch {
      // 高亮模块不可用时沿用纯文本预览。
    }
  },
  { immediate: true }
)
const fileTypeLabel = computed(() => {
  const kind = preview.value?.previewKind
  if (kind === 'image') return '图片'
  if (kind === 'pdf') return 'PDF'
  if (kind === 'docx') return 'Word 文档'
  if (kind === 'xlsx') return 'Excel 工作簿'
  if (kind === 'pptx') return 'PowerPoint 演示文稿'
  if (kind === 'unsupported') return '不支持的文件'
  if (isMarkdown.value) return 'Markdown'
  if (language.value) return languageDisplayName(language.value)
  return preview.value?.binary ? '二进制文件' : '纯文本'
})
const itemCountLabel = computed(() => {
  if (preview.value?.itemCount == null) return ''
  const labels = { pages: '页', sheets: '个工作表', slides: '张幻灯片' }
  const unit = preview.value.itemCountKind ? labels[preview.value.itemCountKind] : '项'
  return `${preview.value.itemCount} ${unit}`
})
const previewLines = computed(() => {
  const content = preview.value?.content ?? ''
  const lines = content.split('\n')
  return (lines.length ? lines : ['']).map((line, index) => ({
    number: index + 1,
    html: highlightLine(line, language.value)
  }))
})

watch(
  () => previewEntry.value?.path,
  () => {
    isEditing.value = false
    copied.value = false
  }
)

onBeforeUnmount(() => {
  clearPinned()
  if (copiedTimer !== null) window.clearTimeout(copiedTimer)
})

function readStoredWidth(): number {
  try {
    return clampWidth(Number(window.localStorage.getItem(STORAGE_KEY)) || DEFAULT_WIDTH)
  } catch {
    return DEFAULT_WIDTH
  }
}

function clampWidth(value: number): number {
  return Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, value))
}

function beginEditing(): void {
  if (!isPreviewEditable.value) return
  previewDraft.value = preview.value?.content ?? ''
  isEditing.value = true
}

function cancelEditing(): void {
  previewDraft.value = preview.value?.content ?? ''
  isEditing.value = false
}

async function saveEditing(): Promise<void> {
  if (await workspaceFilesStore.savePreview()) {
    isEditing.value = false
  }
}

async function copyContent(): Promise<void> {
  const content = isEditing.value ? previewDraft.value : (preview.value?.content ?? '')
  try {
    await navigator.clipboard.writeText(content)
    copied.value = true
    if (copiedTimer !== null) window.clearTimeout(copiedTimer)
    copiedTimer = window.setTimeout(() => {
      copied.value = false
      copiedTimer = null
    }, 1800)
  } catch {
    copied.value = false
  }
}

async function refreshPreview(): Promise<void> {
  if (isPreviewDirty.value) return
  await workspaceFilesStore.refreshPreview()
}

function formatFileSize(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}

function languageForExtension(value: string): string {
  const languages: Record<string, string> = {
    bash: 'bash',
    c: 'c',
    cc: 'cpp',
    cpp: 'cpp',
    cs: 'csharp',
    css: 'css',
    go: 'go',
    h: 'c',
    hpp: 'cpp',
    html: 'xml',
    java: 'java',
    js: 'javascript',
    json: 'json',
    jsx: 'javascript',
    kt: 'kotlin',
    md: 'markdown',
    markdown: 'markdown',
    mjs: 'javascript',
    py: 'python',
    rb: 'ruby',
    rs: 'rust',
    sh: 'bash',
    sql: 'sql',
    swift: 'swift',
    toml: 'ini',
    ts: 'typescript',
    tsx: 'typescript',
    vue: 'xml',
    xml: 'xml',
    yaml: 'yaml',
    yml: 'yaml',
    zsh: 'bash'
  }
  return languages[value] ?? ''
}

function languageDisplayName(value: string): string {
  const names: Record<string, string> = {
    bash: 'Shell',
    cpp: 'C++',
    csharp: 'C#',
    javascript: 'JavaScript',
    typescript: 'TypeScript',
    xml: 'HTML / XML'
  }
  return names[value] ?? value.charAt(0).toUpperCase() + value.slice(1)
}

function highlightLine(line: string, selectedLanguage: string): string {
  const hljs = highlighter.value
  if (selectedLanguage && hljs?.getLanguage(selectedLanguage)) {
    return hljs.highlight(line || ' ', {
      language: selectedLanguage,
      ignoreIllegals: true
    }).value
  }
  return escapeHtml(line || ' ')
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}
</script>

<template>
  <aside
    v-if="isPreviewOpen && previewEntry"
    class="workspace-preview"
    :class="{ overlay: !ui.previewDocked }"
    :style="{ width: ui.previewDocked ? `${displayedWidth}px` : undefined }"
    aria-label="工作区文件预览"
  >
    <ResizeHandle
      v-if="ui.previewDocked"
      v-model="width"
      class="preview-resizer"
      :min="MIN_WIDTH"
      :max="maximumWidth"
      :default-value="DEFAULT_WIDTH"
      label="调整文件预览宽度"
      reverse
    />
    <nav class="preview-tabs" aria-label="打开的文件" data-window-drag>
      <span
        v-for="entry in openedFiles"
        :key="entry.path"
        class="preview-tab"
        :class="{ active: entry.path === previewEntry.path }"
      >
        <button
          :title="entry.path"
          draggable="true"
          @dragstart="beginTabDrag($event, entry.path)"
          @click="switchFile(entry)"
        >
          {{ entry.name }}
        </button>
        <button :aria-label="`关闭文件标签 ${entry.name}`" @click="closeTab(entry.path)">
          <X :size="11" />
        </button>
      </span>
      <button
        class="compare-target"
        title="将当前文件固定为对照，也可拖入文件标签"
        aria-label="固定文件对照"
        :disabled="isPreviewLoading || isPreviewDirty"
        @click="pinCurrent"
        @dragover.prevent
        @drop.prevent="dropToCompare"
      >
        <Columns2 :size="15" />
      </button>
    </nav>
    <header class="preview-header">
      <div class="preview-title-icon" aria-hidden="true">
        <FileImage v-if="preview?.previewKind === 'image'" :size="16" />
        <FileText v-else-if="isMarkdown || preview?.previewKind !== 'text'" :size="16" />
        <FileCode2 v-else :size="16" />
      </div>
      <div class="preview-title">
        <strong :title="previewEntry.path">{{ previewEntry.name }}</strong>
        <span :title="previewEntry.path">{{ previewEntry.path }}</span>
      </div>
      <div class="preview-toolbar">
        <button
          type="button"
          :title="selectedText ? '引用选中片段' : '引用文件'"
          :aria-label="selectedText ? '引用选中片段' : '引用文件'"
          @click="referencePreview"
        >
          <AtSign :size="15" />
        </button>
        <button
          v-if="preview?.previewKind === 'text'"
          type="button"
          :title="copied ? '已复制' : '复制文件内容'"
          @click="copyContent"
        >
          <Check v-if="copied" class="success" :size="15" />
          <Copy v-else :size="15" />
        </button>
        <button
          type="button"
          title="刷新文件内容"
          :disabled="isPreviewLoading || isPreviewDirty"
          @click="refreshPreview"
        >
          <RefreshCw :class="{ spin: isPreviewLoading }" :size="15" />
        </button>
        <button
          v-if="isPreviewEditable && !isEditing"
          type="button"
          title="编辑文件"
          @click="beginEditing"
        >
          <Pencil :size="15" />
        </button>
        <button type="button" title="关闭预览" @click="workspaceFilesStore.closePreview">
          <X :size="16" />
        </button>
      </div>
    </header>

    <div v-if="preview" class="preview-info" aria-label="文件信息">
      <span>{{ fileTypeLabel }}</span>
      <span>{{ formatFileSize(preview.size) }}</span>
      <span>{{ preview.mimeType || preview.encoding || '未知类型' }}</span>
      <span v-if="itemCountLabel">{{ itemCountLabel }}</span>
      <span v-if="preview.truncated" class="warning">内容已截断</span>
    </div>

    <p v-if="referenceNotice" class="reference-notice" role="status">{{ referenceNotice }}</p>
    <p v-if="pinError" role="alert">{{ pinError }}</p>
    <div class="preview-panes" :class="{ comparing: pinned }">
      <PinnedPreview
        v-if="pinned"
        v-bind="pinned"
        :style="{ width: `${splitRatio * 100}%` }"
        @close="clearPinned"
      />
      <ResizeHandle
        v-if="pinned"
        class="comparison-resizer"
        :model-value="splitRatio * paneWidth"
        :min="paneWidth * 0.3"
        :max="paneWidth * 0.7"
        :default-value="paneWidth * 0.5"
        label="调整对照文件宽度"
        @update:model-value="splitRatio = $event / paneWidth"
      />
      <main class="preview-content">
        <div v-if="isPreviewLoading" class="preview-state">
          <LoaderCircle class="spin" :size="24" />
          <strong>正在读取文件</strong>
          <p>内容将在安全校验完成后显示。</p>
        </div>

        <div v-else-if="previewError" class="preview-state danger" role="alert">
          <AlertTriangle :size="24" />
          <strong>文件预览失败</strong>
          <p>{{ previewError }}</p>
        </div>

        <template v-else-if="preview">
          <WorkspaceImagePreview
            v-if="preview.previewKind === 'image' && preview.mediaAvailable"
            :path="preview.path"
            :source-url="mediaObjectUrl"
            :loading="isMediaLoading"
            :error="mediaError"
          />

          <WorkspacePdfPreview
            v-else-if="preview.previewKind === 'pdf' && preview.mediaAvailable"
            :source-url="mediaObjectUrl"
            :loading="isMediaLoading"
            :error="mediaError"
          />

          <WorkspaceOfficePreview
            v-else-if="preview.renderAvailable"
            :source="renderHtml"
            :loading="isRenderLoading"
            :error="renderError"
            :kind="preview.previewKind"
            :slide-index="renderSlideIndex"
            :slide-count="renderSlideCount"
            :warnings="renderWarnings"
            @change-slide="workspaceFilesStore.changePreviewSlide"
          />

          <div v-else-if="preview.binary" class="preview-state">
            <AlertTriangle :size="24" />
            <strong>当前文件暂不支持内嵌预览</strong>
            <p>该文件不会被当作文本读取。请使用受支持的图片、PDF、DOCX、XLSX 或 PPTX 文件。</p>
          </div>

          <textarea
            v-else-if="isEditing"
            v-model="previewDraft"
            class="preview-editor"
            aria-label="编辑文件内容"
            spellcheck="false"
          />

          <div
            v-else-if="isMarkdown && !preview.truncated"
            class="markdown-preview"
            data-quote-source="file"
            :data-quote-label="previewEntry.path"
            @mouseup="captureSelection"
            @keyup="captureSelection"
          >
            <MarkdownRenderer :content="preview.content ?? ''" />
          </div>

          <div v-else class="code-preview" :class="{ truncated: preview.truncated }">
            <div v-if="preview.truncated" class="truncated-banner">
              <AlertTriangle :size="15" />
              文件超过安全预览上限，仅展示前 1 MiB，当前内容不可编辑。
            </div>
            <div
              class="code-lines"
              data-quote-source="file"
              :data-quote-label="previewEntry.path"
              @mouseup="captureSelection"
              @keyup="captureSelection"
            >
              <div v-for="line in previewLines" :key="line.number" class="code-line">
                <span class="line-number" aria-hidden="true">{{ line.number }}</span>
                <!-- highlight.js 只返回经过转义的语法标记；未知语言由 escapeHtml 处理。 -->
                <!-- eslint-disable-next-line vue/no-v-html -->
                <code v-html="line.html" />
              </div>
            </div>
          </div>
        </template>
      </main>
    </div>

    <footer v-if="isEditing" class="preview-footer">
      <span :class="{ dirty: isPreviewDirty }">
        {{ isPreviewDirty ? '有尚未保存的修改' : '内容未修改' }}
      </span>
      <button type="button" :disabled="Boolean(pendingOperation)" @click="cancelEditing">
        取消
      </button>
      <button
        class="primary"
        type="button"
        :disabled="!isPreviewDirty || Boolean(pendingOperation)"
        @click="saveEditing"
      >
        <LoaderCircle v-if="pendingOperation" class="spin" :size="14" />
        <Save v-else :size="14" />
        保存
      </button>
    </footer>

    <p v-if="mutationError" class="preview-mutation-error" role="alert">
      {{ mutationError }}
    </p>
  </aside>
</template>

<style scoped>
.reference-notice {
  margin: 0;
  padding: 6px 12px;
  font-size: 11px;
  color: var(--ui-muted);
}
.workspace-preview {
  position: relative;
  display: grid;
  min-width: 360px;
  min-height: 0;
  grid-template-rows: auto auto minmax(0, 1fr) auto auto;
  border-left: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  background: var(--ui-bg);
  box-shadow: -16px 0 34px rgba(0, 0, 0, 0.12);
  overflow: hidden;
}

.preview-resizer {
  position: absolute;
  z-index: 4;
  width: 7px;
  border: 0;
  background: transparent;
  cursor: col-resize;
  inset: 0 auto 0 -4px;
}

.preview-resizer:hover {
  background: rgba(var(--ui-accent-rgb), 0.18);
}

.preview-header {
  display: grid;
  min-width: 0;
  grid-template-columns: 30px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.12);
  padding: 9px 10px;
}

.preview-title-icon {
  display: grid;
  width: 30px;
  height: 30px;
  border-radius: 7px;
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
  place-items: center;
}

.preview-title {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.preview-title strong,
.preview-title span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-title strong {
  color: var(--ui-text);
  font-size: 12px;
  font-weight: 680;
}

.preview-title span {
  color: var(--ui-subtle);
  font-size: 10px;
}

.preview-toolbar {
  display: flex;
  align-items: center;
  gap: 2px;
}

.preview-toolbar button {
  display: grid;
  width: 28px;
  height: 28px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-subtle);
  cursor: pointer;
  place-items: center;
}

.preview-toolbar button:hover:not(:disabled) {
  background: rgba(var(--ui-text-rgb), 0.05);
  color: var(--ui-text);
}

.preview-toolbar button:disabled {
  cursor: not-allowed;
  opacity: 0.36;
}

.preview-toolbar .success {
  color: var(--ui-success);
}

.preview-info {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 6px;
  overflow: auto hidden;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.09);
  padding: 6px 10px;
  scrollbar-width: none;
}

.preview-info span {
  flex: 0 0 auto;
  border-radius: 999px;
  background: rgba(var(--ui-text-rgb), 0.035);
  color: var(--ui-subtle);
  font-size: 9px;
  padding: 3px 7px;
}

.preview-info .warning {
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
}

.preview-content {
  min-width: 0;
  min-height: 0;
  overflow: hidden;
}

.preview-state {
  display: grid;
  height: 100%;
  min-height: 220px;
  align-content: center;
  justify-items: center;
  gap: 8px;
  color: var(--ui-subtle);
  padding: 30px;
  text-align: center;
}

.preview-state strong {
  color: var(--ui-text);
  font-size: 13px;
}

.preview-state p {
  max-width: 360px;
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
}

.preview-state.danger {
  color: var(--ui-danger);
}

.markdown-preview {
  height: 100%;
  overflow: auto;
  color: var(--ui-text);
  padding: 22px clamp(18px, 4vw, 40px) 50px;
  user-select: text;
}

.code-preview {
  height: 100%;
  overflow: auto;
  background: var(--ui-bg);
  color: var(--ui-text);
  user-select: text;
}

.truncated-banner {
  position: sticky;
  z-index: 2;
  top: 0;
  display: flex;
  align-items: center;
  gap: 7px;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  background: rgba(var(--ui-text-rgb), 0.96);
  color: var(--ui-accent);
  font-size: 10px;
  line-height: 1.45;
  padding: 8px 12px;
}

.code-lines {
  display: table;
  min-width: 100%;
  padding: 10px 0 32px;
  font:
    12px/1.62 ui-monospace,
    SFMono-Regular,
    Menlo,
    Monaco,
    Consolas,
    monospace;
}

.code-line {
  display: table-row;
}

.code-line:hover {
  background: rgba(var(--ui-text-rgb), 0.025);
}

.line-number,
.code-line code {
  display: table-cell;
  white-space: pre;
}

.line-number {
  width: 1%;
  border-right: 1px solid rgba(var(--ui-text-rgb), 0.055);
  color: var(--ui-subtle);
  padding: 0 12px 0 14px;
  text-align: right;
  user-select: none;
}

.code-line code {
  min-width: 100%;
  padding: 0 18px;
}

.preview-editor {
  box-sizing: border-box;
  width: 100%;
  height: 100%;
  resize: none;
  border: 0;
  background: var(--ui-bg);
  color: var(--ui-text);
  outline: none;
  padding: 16px 18px 40px;
  font:
    12px/1.62 ui-monospace,
    SFMono-Regular,
    Menlo,
    Monaco,
    Consolas,
    monospace;
  tab-size: 2;
  user-select: text;
}

.preview-footer {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 7px;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  background: var(--ui-bg);
  padding: 8px 10px;
}

.preview-footer span {
  overflow: hidden;
  color: var(--ui-subtle);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-footer span.dirty {
  color: var(--ui-accent);
}

.preview-footer button {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 5px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  border-radius: 7px;
  background: rgba(var(--ui-text-rgb), 0.03);
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 10px;
  font-size: 11px;
}

.preview-footer button.primary {
  border-color: var(--ui-accent);
  background: var(--ui-accent);
  color: var(--ui-bg);
  font-weight: 700;
}

.preview-footer button:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.preview-mutation-error {
  margin: 0;
  border-top: 1px solid rgba(var(--ui-danger-rgb), 0.2);
  background: rgba(var(--ui-danger-rgb), 0.08);
  color: var(--ui-danger);
  font-size: 10px;
  line-height: 1.45;
  padding: 7px 10px;
}

.spin {
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.workspace-preview {
  position: relative;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  min-width: 0;
  container-type: inline-size;
  border: 1px solid var(--ui-border);
  background: var(--ui-surface);
}
.workspace-preview.overlay {
  position: absolute;
  inset: 0;
  z-index: 50;
  width: 100%;
}
.preview-resizer {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 6px;
}
.preview-tabs {
  height: var(--ui-header-height);
  min-height: var(--ui-header-height);
  display: flex;
  flex-shrink: 0;
  overflow-x: auto;
  min-height: 36px;
  border-bottom: 1px solid var(--ui-border);
  background: var(--ui-sidebar);
}
.preview-tab {
  display: flex;
  flex-shrink: 0;
  min-width: 80px;
  max-width: 180px;
  border-right: 1px solid var(--ui-border);
}
.preview-tab.active {
  background: var(--ui-surface);
  box-shadow: inset 0 2px var(--ui-accent);
}
.preview-tab button {
  border: 0;
  padding: 7px;
  background: transparent;
  color: var(--ui-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11px;
}
.preview-tab button:last-child {
  flex-shrink: 0;
}
.compare-target {
  color: var(--ui-accent);
  border: 0;
  background: transparent;
  padding: 8px;
  margin-left: auto;
}
.preview-header,
.preview-info,
.edit-footer {
  flex-shrink: 0;
}
.preview-header {
  padding: 10px 12px;
}
.preview-panes {
  display: flex;
  flex: 1;
  min-height: 0;
  min-width: 0;
}
.preview-content {
  flex: 1;
  min-width: 0;
  min-height: 0;
}
.preview-panes :deep(.pinned-preview) {
  flex-shrink: 0;
}
@container (max-width: 620px) {
  .preview-panes.comparing {
    flex-direction: column;
  }
  .pinned-preview {
    width: 100% !important;
    height: 45%;
    border-bottom: 1px solid var(--ui-border);
  }
  .comparison-resizer {
    display: none;
  }
}
</style>
