<script setup lang="ts">
import {
  AlertTriangle,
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
import hljs from 'highlight.js/lib/common'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import MarkdownRenderer from '../chat/MarkdownRenderer.vue'
import { useWorkspaceFilesStore } from '../../stores/workspaceFiles'
import WorkspaceImagePreview from './WorkspaceImagePreview.vue'
import WorkspaceOfficePreview from './WorkspaceOfficePreview.vue'
import WorkspacePdfPreview from './WorkspacePdfPreview.vue'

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
const copied = ref(false)
let copiedTimer: number | null = null
let resizeOriginX = 0
let resizeOriginWidth = 0

const extension = computed(() => {
  const path = previewEntry.value?.path ?? ''
  const index = path.lastIndexOf('.')
  return index >= 0 ? path.slice(index + 1).toLowerCase() : ''
})
const isMarkdown = computed(() => extension.value === 'md' || extension.value === 'markdown')
const language = computed(() => languageForExtension(extension.value))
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
  stopResize()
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

function startResize(event: PointerEvent): void {
  if (event.button !== 0) return
  event.preventDefault()
  resizeOriginX = event.clientX
  resizeOriginWidth = width.value
  window.addEventListener('pointermove', handleResize)
  window.addEventListener('pointerup', stopResize, { once: true })
  document.body.classList.add('workspace-preview-resizing')
}

function handleResize(event: PointerEvent): void {
  width.value = clampWidth(resizeOriginWidth + resizeOriginX - event.clientX)
}

function stopResize(): void {
  window.removeEventListener('pointermove', handleResize)
  window.removeEventListener('pointerup', stopResize)
  document.body.classList.remove('workspace-preview-resizing')
  try {
    window.localStorage.setItem(STORAGE_KEY, String(width.value))
  } catch {
    // 本地存储不可用时仅保留当前会话宽度。
  }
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
  if (selectedLanguage && hljs.getLanguage(selectedLanguage)) {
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
    :style="{ width: `${width}px` }"
    aria-label="工作区文件预览"
  >
    <button
      class="preview-resizer"
      type="button"
      aria-label="调整文件预览宽度"
      @pointerdown="startResize"
    />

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

        <div v-else-if="isMarkdown && !preview.truncated" class="markdown-preview">
          <MarkdownRenderer :content="preview.content ?? ''" />
        </div>

        <div v-else class="code-preview" :class="{ truncated: preview.truncated }">
          <div v-if="preview.truncated" class="truncated-banner">
            <AlertTriangle :size="15" />
            文件超过安全预览上限，仅展示前 1 MiB，当前内容不可编辑。
          </div>
          <div class="code-lines">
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
.workspace-preview {
  position: relative;
  display: grid;
  min-width: 360px;
  min-height: 0;
  grid-template-rows: auto auto minmax(0, 1fr) auto auto;
  border-left: 1px solid rgba(187, 153, 85, 0.18);
  background: #13151a;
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
  background: rgba(187, 153, 85, 0.18);
}

.preview-header {
  display: grid;
  min-width: 0;
  grid-template-columns: 30px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  border-bottom: 1px solid rgba(187, 153, 85, 0.12);
  padding: 9px 10px;
}

.preview-title-icon {
  display: grid;
  width: 30px;
  height: 30px;
  border-radius: 7px;
  background: rgba(187, 153, 85, 0.1);
  color: #d5b468;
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
  color: #eee6d7;
  font-size: 12px;
  font-weight: 680;
}

.preview-title span {
  color: #81796b;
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
  color: #91897b;
  cursor: pointer;
  place-items: center;
}

.preview-toolbar button:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.05);
  color: #e7ddca;
}

.preview-toolbar button:disabled {
  cursor: not-allowed;
  opacity: 0.36;
}

.preview-toolbar .success {
  color: #8fd0a7;
}

.preview-info {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 6px;
  overflow: auto hidden;
  border-bottom: 1px solid rgba(187, 153, 85, 0.09);
  padding: 6px 10px;
  scrollbar-width: none;
}

.preview-info span {
  flex: 0 0 auto;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.035);
  color: #91897c;
  font-size: 9px;
  padding: 3px 7px;
}

.preview-info .warning {
  background: rgba(218, 170, 81, 0.1);
  color: #d5b567;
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
  color: #9a9183;
  padding: 30px;
  text-align: center;
}

.preview-state strong {
  color: #ded5c6;
  font-size: 13px;
}

.preview-state p {
  max-width: 360px;
  margin: 0;
  font-size: 11px;
  line-height: 1.6;
}

.preview-state.danger {
  color: #ef9d92;
}

.markdown-preview {
  height: 100%;
  overflow: auto;
  color: #d9d1c3;
  padding: 22px clamp(18px, 4vw, 40px) 50px;
  user-select: text;
}

.code-preview {
  height: 100%;
  overflow: auto;
  background: #101217;
  color: #d8d4cc;
  user-select: text;
}

.truncated-banner {
  position: sticky;
  z-index: 2;
  top: 0;
  display: flex;
  align-items: center;
  gap: 7px;
  border-bottom: 1px solid rgba(218, 170, 81, 0.2);
  background: rgba(31, 27, 19, 0.96);
  color: #d5b567;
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
  background: rgba(255, 255, 255, 0.025);
}

.line-number,
.code-line code {
  display: table-cell;
  white-space: pre;
}

.line-number {
  width: 1%;
  border-right: 1px solid rgba(255, 255, 255, 0.055);
  color: #555b66;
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
  background: #101217;
  color: #e7dfd1;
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
  border-top: 1px solid rgba(187, 153, 85, 0.14);
  background: #17191e;
  padding: 8px 10px;
}

.preview-footer span {
  overflow: hidden;
  color: #777165;
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-footer span.dirty {
  color: #d5b567;
}

.preview-footer button {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 5px;
  border: 1px solid rgba(187, 153, 85, 0.18);
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.03);
  color: #cfc6b6;
  cursor: pointer;
  padding: 0 10px;
  font-size: 11px;
}

.preview-footer button.primary {
  border-color: #bb9955;
  background: #bb9955;
  color: #111318;
  font-weight: 700;
}

.preview-footer button:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

.preview-mutation-error {
  margin: 0;
  border-top: 1px solid rgba(230, 118, 101, 0.2);
  background: rgba(230, 118, 101, 0.08);
  color: #ffaaa0;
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

@media (max-width: 1500px) {
  .workspace-preview {
    position: absolute;
    z-index: 20;
    width: 100% !important;
    min-width: 0;
    inset: 0;
  }

  .preview-resizer {
    display: none;
  }
}
</style>

<style>
body.workspace-preview-resizing {
  cursor: col-resize;
  user-select: none;
}
</style>
