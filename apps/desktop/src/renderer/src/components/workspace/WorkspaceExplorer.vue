<script setup lang="ts">
import {
  AlertTriangle,
  ArrowLeft,
  AtSign,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Eye,
  EyeOff,
  File,
  FilePlus2,
  Folder,
  FolderOpen,
  FolderPlus,
  LoaderCircle,
  Pencil,
  Plus,
  RefreshCcw,
  Save,
  Search,
  Trash2,
  X
} from '@lucide/vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import { useChatStore } from '../../stores/chat'
import { useWorkspaceFilesStore } from '../../stores/workspaceFiles'
import type {
  WorkspaceEntry,
  WorkspaceEntryKind,
  WorkspaceTreeRow
} from '../../stores/workspaceFiles'

const chatStore = useChatStore()
const workspaceFilesStore = useWorkspaceFilesStore()
const { activeConversationId, activeWorkspace } = storeToRefs(chatStore)
const {
  includeHidden,
  isPreviewDirty,
  isPreviewEditable,
  isPreviewLoading,
  isSearching,
  isTreeLoading,
  mutationError,
  pendingOperation,
  preview,
  previewDraft,
  previewError,
  searchError,
  searchKind,
  searchQuery,
  searchResults,
  searchTruncated,
  selectedEntry,
  treeError,
  treeRows,
  truncatedPaths
} = storeToRefs(workspaceFilesStore)

const isOpen = ref(true)
const viewMode = ref<'browse' | 'preview'>('browse')
const createKind = ref<WorkspaceEntryKind>('file')
const isCreateFormOpen = ref(false)
const isRenameFormOpen = ref(false)
const newEntryName = ref('')
const renameDraft = ref('')
const pendingDeleteEntry = ref<WorkspaceEntry | null>(null)
const isNameInputComposing = ref(false)
let searchTimer: number | null = null

const hasWorkspace = computed(() => Boolean(activeWorkspace.value.workspacePath))
const accessStatus = computed(() => activeWorkspace.value.accessStatus ?? 'unknown')
const selectedParentPath = computed(() => {
  if (!selectedEntry.value) {
    return ''
  }
  return selectedEntry.value.kind === 'directory'
    ? selectedEntry.value.path
    : parentPath(selectedEntry.value.path)
})
const isSearchMode = computed(() => Boolean(searchQuery.value.trim()))

watch(
  [activeConversationId, () => activeWorkspace.value.workspacePath, accessStatus],
  ([conversationId, workspacePath, status], previous) => {
    const [previousConversationId, previousWorkspacePath] = previous ?? []
    workspaceFilesStore.activateConversation(
      conversationId,
      conversationId !== previousConversationId || workspacePath !== previousWorkspacePath
    )
    viewMode.value = 'browse'
    closeForms()

    if (conversationId && workspacePath && status !== 'missing' && status !== 'denied') {
      void workspaceFilesStore.loadTree('', true)
    }
  },
  { immediate: true }
)

watch([searchQuery, searchKind], () => {
  if (searchTimer !== null) {
    window.clearTimeout(searchTimer)
  }
  searchTimer = window.setTimeout(() => {
    void workspaceFilesStore.searchWorkspace()
  }, 260)
})

onBeforeUnmount(() => {
  if (searchTimer !== null) {
    window.clearTimeout(searchTimer)
  }
})

function togglePanel(): void {
  isOpen.value = !isOpen.value
}

async function handleTreeEntry(entry: WorkspaceEntry): Promise<void> {
  await workspaceFilesStore.selectWorkspaceEntry(entry)
  if (entry.kind === 'file') {
    viewMode.value = 'preview'
  }
}

function handleInsertReference(entry: WorkspaceEntry): void {
  chatStore.addWorkspaceReference({ kind: entry.kind, path: entry.path, name: entry.name })
}

function openCreateForm(kind: WorkspaceEntryKind): void {
  createKind.value = kind
  newEntryName.value = ''
  isRenameFormOpen.value = false
  isCreateFormOpen.value = true
}

async function submitCreate(): Promise<void> {
  if (isNameInputComposing.value || !newEntryName.value.trim()) {
    return
  }
  const created = await workspaceFilesStore.createEntry(
    selectedParentPath.value,
    newEntryName.value,
    createKind.value
  )
  if (created) {
    isCreateFormOpen.value = false
    newEntryName.value = ''
  }
}

function openRenameForm(): void {
  if (!selectedEntry.value) {
    return
  }
  renameDraft.value = selectedEntry.value.name
  isCreateFormOpen.value = false
  isRenameFormOpen.value = true
}

async function submitRename(): Promise<void> {
  if (isNameInputComposing.value || !selectedEntry.value || !renameDraft.value.trim()) {
    return
  }
  const renamed = await workspaceFilesStore.renameEntry(selectedEntry.value, renameDraft.value)
  if (renamed) {
    isRenameFormOpen.value = false
  }
}

function handleNameKeydown(event: KeyboardEvent, submit: () => void): void {
  if (
    event.isComposing ||
    isNameInputComposing.value ||
    event.keyCode === 229 ||
    (event.key !== 'Enter' && event.key !== 'Escape')
  ) {
    return
  }
  event.preventDefault()
  if (event.key === 'Escape') {
    closeForms()
    return
  }
  submit()
}

function closeForms(): void {
  isCreateFormOpen.value = false
  isRenameFormOpen.value = false
  newEntryName.value = ''
  renameDraft.value = ''
}

async function savePreview(): Promise<void> {
  await workspaceFilesStore.savePreview()
}

function requestDelete(entry: WorkspaceEntry): void {
  pendingDeleteEntry.value = entry
}

async function confirmDelete(): Promise<void> {
  const entry = pendingDeleteEntry.value
  if (!entry) {
    return
  }
  const deleted = await workspaceFilesStore.deleteEntry(entry)
  if (deleted) {
    pendingDeleteEntry.value = null
    viewMode.value = 'browse'
  }
}

function clearSearch(): void {
  searchQuery.value = ''
  workspaceFilesStore.searchWorkspace()
}

function backToBrowser(): void {
  viewMode.value = 'browse'
}

function rowPadding(row: WorkspaceTreeRow): string {
  return `${8 + Math.min(row.depth, 12) * 14}px`
}

function formatFileSize(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / (1024 * 1024)).toFixed(1)} MB`
}

function formatUpdatedAt(value?: number): string {
  return value ? new Date(value).toLocaleString('zh-CN') : '未知'
}

function parentPath(path: string): string {
  const index = path.lastIndexOf('/')
  return index < 0 ? '' : path.slice(0, index)
}
</script>

<template>
  <aside class="workspace-explorer" :class="{ collapsed: !isOpen }" aria-label="工作区文件">
    <button
      v-if="!isOpen"
      class="panel-toggle collapsed-toggle"
      type="button"
      title="展开工作区文件"
      aria-label="展开工作区文件"
      @click="togglePanel"
    >
      <FolderOpen :size="18" />
      <ChevronLeft :size="14" />
    </button>

    <template v-else>
      <header class="explorer-header">
        <div>
          <strong>工作区文件</strong>
          <span>{{ activeWorkspace.workspaceName || '当前工作区' }}</span>
        </div>
        <button
          class="panel-toggle"
          type="button"
          title="折叠工作区文件"
          aria-label="折叠工作区文件"
          @click="togglePanel"
        >
          <ChevronRight :size="16" />
        </button>
      </header>

      <div v-if="!hasWorkspace" class="explorer-state">
        <FolderOpen :size="28" />
        <strong>尚未选择工作区</strong>
        <p>请先在聊天顶部选择工作区。</p>
      </div>

      <div v-else-if="accessStatus === 'missing'" class="explorer-state danger">
        <AlertTriangle :size="28" />
        <strong>工作区不存在</strong>
        <p>目录可能已移动或删除，请重新选择工作区。历史消息不受影响。</p>
      </div>

      <div v-else-if="accessStatus === 'denied'" class="explorer-state danger">
        <AlertTriangle :size="28" />
        <strong>没有文件访问权限</strong>
        <p>请完成 macOS 隐私授权并在聊天顶部重新检测。</p>
      </div>

      <template v-else>
        <p v-if="accessStatus === 'partial'" class="access-warning" role="status">
          工作区只能部分访问，部分文件或命令可能失败。
        </p>

        <div class="explorer-toolbar">
          <button
            type="button"
            title="刷新文件树"
            aria-label="刷新文件树"
            :disabled="isTreeLoading"
            @click="workspaceFilesStore.refreshTree"
          >
            <LoaderCircle v-if="isTreeLoading" class="spin" :size="15" />
            <RefreshCcw v-else :size="15" />
          </button>
          <button
            type="button"
            :title="includeHidden ? '隐藏点文件' : '显示隐藏文件'"
            :aria-label="includeHidden ? '隐藏点文件' : '显示隐藏文件'"
            :aria-pressed="includeHidden"
            @click="workspaceFilesStore.setIncludeHidden(!includeHidden)"
          >
            <EyeOff v-if="includeHidden" :size="15" />
            <Eye v-else :size="15" />
          </button>
          <button
            type="button"
            title="新建文件"
            aria-label="新建文件"
            @click="openCreateForm('file')"
          >
            <FilePlus2 :size="15" />
          </button>
          <button
            type="button"
            title="新建目录"
            aria-label="新建目录"
            @click="openCreateForm('directory')"
          >
            <FolderPlus :size="15" />
          </button>
        </div>

        <div class="search-row">
          <Search :size="14" />
          <input
            v-model="searchQuery"
            type="search"
            placeholder="搜索文件或目录..."
            aria-label="搜索工作区"
          />
          <button v-if="searchQuery" type="button" aria-label="清除搜索" @click="clearSearch">
            <X :size="13" />
          </button>
          <select v-model="searchKind" aria-label="搜索类型">
            <option value="all">全部</option>
            <option value="file">文件</option>
            <option value="directory">目录</option>
          </select>
        </div>

        <form v-if="isCreateFormOpen" class="inline-form" @submit.prevent="submitCreate">
          <Plus :size="14" />
          <input
            v-model="newEntryName"
            :placeholder="createKind === 'file' ? '文件名' : '目录名'"
            :aria-label="createKind === 'file' ? '新文件名' : '新目录名'"
            autofocus
            @compositionstart="isNameInputComposing = true"
            @compositionend="isNameInputComposing = false"
            @keydown="handleNameKeydown($event, submitCreate)"
          />
          <button type="submit" :disabled="Boolean(pendingOperation) || !newEntryName.trim()">
            创建
          </button>
          <button type="button" aria-label="取消新建" @click="closeForms"><X :size="13" /></button>
        </form>

        <form v-if="isRenameFormOpen" class="inline-form" @submit.prevent="submitRename">
          <Pencil :size="14" />
          <input
            v-model="renameDraft"
            aria-label="新名称"
            autofocus
            @compositionstart="isNameInputComposing = true"
            @compositionend="isNameInputComposing = false"
            @keydown="handleNameKeydown($event, submitRename)"
          />
          <button type="submit" :disabled="Boolean(pendingOperation) || !renameDraft.trim()">
            保存
          </button>
          <button type="button" aria-label="取消重命名" @click="closeForms">
            <X :size="13" />
          </button>
        </form>

        <p v-if="treeError || searchError || mutationError" class="explorer-error" role="alert">
          {{ treeError || searchError || mutationError }}
        </p>

        <section v-if="viewMode === 'preview' && selectedEntry" class="preview-panel">
          <header>
            <button type="button" aria-label="返回文件树" @click="backToBrowser">
              <ArrowLeft :size="15" />
            </button>
            <div>
              <strong :title="selectedEntry.path">{{ selectedEntry.name }}</strong>
              <span :title="selectedEntry.path">{{ selectedEntry.path }}</span>
            </div>
          </header>

          <div v-if="isPreviewLoading" class="explorer-state compact">
            <LoaderCircle class="spin" :size="22" />
            <p>正在安全读取预览...</p>
          </div>
          <p v-else-if="previewError" class="explorer-error" role="alert">{{ previewError }}</p>
          <template v-else-if="preview">
            <dl class="preview-meta">
              <div>
                <dt>大小</dt>
                <dd>{{ formatFileSize(preview.size) }}</dd>
              </div>
              <div>
                <dt>编码</dt>
                <dd>{{ preview.encoding || '未知' }}</dd>
              </div>
              <div>
                <dt>更新</dt>
                <dd>{{ formatUpdatedAt(preview.updatedAt) }}</dd>
              </div>
            </dl>

            <div v-if="preview.binary" class="safe-placeholder">
              <AlertTriangle :size="22" />
              <strong>二进制文件不可预览</strong>
              <p>为避免损坏内容，此处只显示文件元数据。</p>
            </div>
            <div v-else-if="preview.truncated" class="safe-placeholder">
              <AlertTriangle :size="22" />
              <strong>文件内容已截断</strong>
              <p>文件过大，只展示后端返回的安全片段，不能在此保存。</p>
              <pre v-if="preview.content">{{ preview.content }}</pre>
            </div>
            <textarea
              v-else
              v-model="previewDraft"
              class="preview-editor"
              aria-label="文件内容"
              spellcheck="false"
            />

            <div class="preview-actions">
              <button type="button" @click="handleInsertReference(selectedEntry)">
                <AtSign :size="14" />引用
              </button>
              <button type="button" @click="openRenameForm"><Pencil :size="14" />重命名</button>
              <button
                type="button"
                :disabled="!isPreviewEditable || !isPreviewDirty || Boolean(pendingOperation)"
                @click="savePreview"
              >
                <Save :size="14" />保存
              </button>
              <button class="danger" type="button" @click="requestDelete(selectedEntry)">
                <Trash2 :size="14" />删除
              </button>
            </div>
          </template>
        </section>

        <section v-else class="browser-panel" aria-label="工作区文件列表">
          <div v-if="isSearching" class="explorer-state compact">
            <LoaderCircle class="spin" :size="22" />
            <p>正在搜索...</p>
          </div>

          <template v-else-if="isSearchMode">
            <div
              v-for="entry in searchResults"
              :key="`search:${entry.path}`"
              class="entry-row search-result"
              role="button"
              tabindex="0"
              @click="handleTreeEntry(entry)"
              @keydown.enter.prevent="handleTreeEntry(entry)"
              @keydown.space.prevent="handleTreeEntry(entry)"
            >
              <Folder v-if="entry.kind === 'directory'" :size="15" />
              <File v-else :size="15" />
              <span
                ><strong>{{ entry.name }}</strong
                ><small>{{ entry.path }}</small></span
              >
              <button
                type="button"
                :aria-label="`引用 ${entry.path}`"
                @click.stop="handleInsertReference(entry)"
              >
                <AtSign :size="13" />
              </button>
            </div>
            <div v-if="!searchResults.length" class="explorer-state compact">
              <p>没有匹配的文件或目录。</p>
            </div>
            <p v-if="searchTruncated" class="truncated-note">
              搜索结果已达到上限，请缩小关键词范围。
            </p>
          </template>

          <template v-else>
            <div v-if="isTreeLoading && !treeRows.length" class="explorer-state compact">
              <LoaderCircle class="spin" :size="22" />
              <p>正在读取文件树...</p>
            </div>
            <div
              v-for="row in treeRows"
              v-else
              :key="row.path"
              class="entry-row"
              :class="{ selected: selectedEntry?.path === row.path }"
              role="treeitem"
              tabindex="0"
              :aria-expanded="row.kind === 'directory' ? row.expanded : undefined"
              :style="{ paddingLeft: rowPadding(row) }"
              @click="handleTreeEntry(row)"
              @keydown.enter.prevent="handleTreeEntry(row)"
              @keydown.space.prevent="handleTreeEntry(row)"
            >
              <LoaderCircle v-if="row.loading" class="spin" :size="14" />
              <ChevronDown v-else-if="row.kind === 'directory' && row.expanded" :size="14" />
              <ChevronRight v-else-if="row.kind === 'directory'" :size="14" />
              <span v-else class="tree-spacer" />
              <FolderOpen v-if="row.kind === 'directory' && row.expanded" :size="15" />
              <Folder v-else-if="row.kind === 'directory'" :size="15" />
              <File v-else :size="15" />
              <span class="entry-name" :title="row.path">{{ row.name }}</span>
              <button
                type="button"
                :aria-label="`引用 ${row.path}`"
                @click.stop="handleInsertReference(row)"
              >
                <AtSign :size="13" />
              </button>
            </div>
            <div v-if="!isTreeLoading && !treeRows.length" class="explorer-state compact">
              <p>工作区为空。</p>
            </div>
            <p v-if="truncatedPaths.length" class="truncated-note">
              目录内容已截断，可使用搜索定位更多文件。
            </p>
          </template>
        </section>

        <footer v-if="viewMode === 'browse' && selectedEntry" class="selection-actions">
          <span :title="selectedEntry.path">{{ selectedEntry.name }}</span>
          <button
            type="button"
            title="添加 @引用"
            aria-label="添加 @引用"
            @click="handleInsertReference(selectedEntry)"
          >
            <AtSign :size="14" />
          </button>
          <button type="button" title="重命名" aria-label="重命名" @click="openRenameForm">
            <Pencil :size="14" />
          </button>
          <button
            type="button"
            class="danger"
            title="删除"
            aria-label="删除"
            @click="requestDelete(selectedEntry)"
          >
            <Trash2 :size="14" />
          </button>
        </footer>
      </template>
    </template>

    <Teleport to="body">
      <div v-if="pendingDeleteEntry" class="confirm-backdrop">
        <section
          role="dialog"
          aria-modal="true"
          aria-labelledby="workspace-delete-title"
          class="confirm-dialog"
        >
          <h2 id="workspace-delete-title">
            删除{{ pendingDeleteEntry.kind === 'directory' ? '目录' : '文件' }}？
          </h2>
          <p>
            <strong>{{ pendingDeleteEntry.path }}</strong>
          </p>
          <p>该操作会永久删除工作区内容，无法撤销。</p>
          <div>
            <button type="button" @click="pendingDeleteEntry = null">取消</button>
            <button
              class="danger"
              type="button"
              :disabled="Boolean(pendingOperation)"
              @click="confirmDelete"
            >
              确认删除
            </button>
          </div>
        </section>
      </div>
    </Teleport>
  </aside>
</template>

<style scoped>
.workspace-explorer {
  display: grid;
  width: 340px;
  min-width: 0;
  min-height: 0;
  grid-template-rows: auto auto auto auto minmax(0, 1fr) auto;
  border-left: 1px solid rgba(187, 153, 85, 0.18);
  background: #17191f;
  overflow: hidden;
}
.workspace-explorer.collapsed {
  width: 44px;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding-top: 10px;
}
.explorer-header {
  display: flex;
  min-width: 0;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-bottom: 1px solid rgba(187, 153, 85, 0.14);
  padding: 12px;
}
.explorer-header > div {
  display: grid;
  min-width: 0;
  gap: 2px;
}
.explorer-header strong,
.explorer-header span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.explorer-header strong {
  color: #f2e9d8;
  font-size: 14px;
}
.explorer-header span {
  color: #8f8778;
  font-size: 11px;
}
button {
  font: inherit;
}
.panel-toggle,
.explorer-toolbar button,
.search-row button,
.entry-row > button,
.preview-panel header > button,
.selection-actions button {
  display: grid;
  width: 30px;
  height: 30px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: #a69d8d;
  cursor: pointer;
  padding: 0;
}
.panel-toggle:hover,
.explorer-toolbar button:hover,
.search-row button:hover,
.entry-row > button:hover,
.preview-panel header > button:hover,
.selection-actions button:hover {
  border-color: rgba(187, 153, 85, 0.28);
  background: rgba(187, 153, 85, 0.1);
  color: #d8b66d;
}
.collapsed-toggle {
  margin-top: 0;
}
.explorer-toolbar {
  display: flex;
  gap: 5px;
  padding: 8px 10px 0;
}
.explorer-toolbar button:disabled {
  cursor: wait;
  opacity: 0.48;
}
.search-row {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 5px;
  margin: 8px 10px;
  border: 1px solid rgba(187, 153, 85, 0.18);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.025);
  color: #81796b;
  padding: 3px 4px 3px 8px;
}
.search-row input,
.search-row select,
.inline-form input {
  min-width: 0;
  border: 0;
  background: transparent;
  color: #e9e0d0;
  outline: none;
  font-size: 12px;
}
.search-row select {
  max-width: 62px;
  color: #aca393;
}
.inline-form {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto 28px;
  align-items: center;
  gap: 6px;
  margin: 0 10px 8px;
  border: 1px solid rgba(187, 153, 85, 0.28);
  border-radius: 8px;
  background: rgba(187, 153, 85, 0.07);
  color: #bb9955;
  padding: 6px 7px;
}
.inline-form button {
  min-height: 28px;
  border: 0;
  border-radius: 6px;
  background: rgba(187, 153, 85, 0.14);
  color: #e4d7bd;
  cursor: pointer;
  padding: 0 8px;
}
.inline-form button:last-child {
  display: grid;
  width: 28px;
  place-items: center;
  padding: 0;
}
.browser-panel,
.preview-panel {
  min-height: 0;
  overflow: auto;
  padding: 0 8px 8px;
}
.entry-row {
  display: grid;
  width: 100%;
  min-width: 0;
  min-height: 32px;
  grid-template-columns: 16px 16px minmax(0, 1fr) 28px;
  align-items: center;
  gap: 5px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: #cfc6b6;
  cursor: pointer;
  padding: 0 4px;
  text-align: left;
}
.entry-row:hover,
.entry-row.selected {
  background: rgba(187, 153, 85, 0.09);
}
.entry-row.selected {
  color: #f1e7d5;
}
.entry-name,
.search-result span {
  overflow: hidden;
  min-width: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tree-spacer {
  width: 14px;
}
.search-result {
  grid-template-columns: 18px minmax(0, 1fr) 28px;
  min-height: 44px;
  padding: 4px 6px;
}
.search-result span {
  display: grid;
  gap: 2px;
}
.search-result strong,
.search-result small {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.search-result strong {
  font-size: 12px;
}
.search-result small {
  color: #81796b;
  font-size: 10px;
}
.explorer-state {
  display: grid;
  min-height: 150px;
  place-content: center;
  justify-items: center;
  gap: 7px;
  color: #978e7f;
  padding: 20px;
  text-align: center;
}
.explorer-state.compact {
  min-height: 86px;
  padding: 12px;
}
.explorer-state.danger {
  color: #e5a69b;
}
.explorer-state strong {
  color: #ded4c3;
  font-size: 13px;
}
.explorer-state p {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
}
.access-warning,
.explorer-error,
.truncated-note {
  margin: 0 10px 8px;
  border-radius: 7px;
  font-size: 11px;
  line-height: 1.45;
  padding: 7px 8px;
}
.access-warning,
.truncated-note {
  background: rgba(218, 170, 81, 0.09);
  color: #d6b66f;
}
.explorer-error {
  background: rgba(230, 118, 101, 0.1);
  color: #ffb4a8;
}
.preview-panel {
  display: grid;
  align-content: start;
  gap: 10px;
}
.preview-panel header {
  display: grid;
  grid-template-columns: 30px minmax(0, 1fr);
  align-items: center;
  gap: 7px;
  padding: 4px 0;
}
.preview-panel header div {
  display: grid;
  min-width: 0;
  gap: 2px;
}
.preview-panel header strong,
.preview-panel header span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.preview-panel header strong {
  color: #eee4d2;
  font-size: 13px;
}
.preview-panel header span {
  color: #81796b;
  font-size: 10px;
}
.preview-meta {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 5px;
  margin: 0;
}
.preview-meta div {
  min-width: 0;
  border: 1px solid rgba(187, 153, 85, 0.14);
  border-radius: 7px;
  padding: 6px;
}
.preview-meta dt,
.preview-meta dd {
  overflow: hidden;
  margin: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.preview-meta dt {
  color: #81796b;
  font-size: 9px;
}
.preview-meta dd {
  margin-top: 2px;
  color: #cfc5b4;
  font-size: 10px;
}
.preview-editor {
  box-sizing: border-box;
  width: 100%;
  min-height: 280px;
  resize: vertical;
  border: 1px solid rgba(187, 153, 85, 0.18);
  border-radius: 8px;
  background: #101217;
  color: #e8decc;
  outline: none;
  padding: 10px;
  font:
    12px/1.55 ui-monospace,
    SFMono-Regular,
    Menlo,
    Monaco,
    Consolas,
    monospace;
  user-select: text;
}
.preview-editor:focus {
  border-color: rgba(187, 153, 85, 0.5);
}
.safe-placeholder {
  display: grid;
  justify-items: center;
  gap: 7px;
  border: 1px dashed rgba(187, 153, 85, 0.24);
  border-radius: 8px;
  color: #a79d8d;
  padding: 20px 12px;
  text-align: center;
}
.safe-placeholder strong {
  color: #ddd1bd;
  font-size: 13px;
}
.safe-placeholder p {
  margin: 0;
  font-size: 11px;
  line-height: 1.5;
}
.safe-placeholder pre {
  overflow: auto;
  width: 100%;
  max-height: 220px;
  margin: 6px 0 0;
  background: #101217;
  color: #cfc5b4;
  padding: 8px;
  text-align: left;
  white-space: pre-wrap;
  user-select: text;
}
.preview-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.preview-actions button {
  display: inline-flex;
  min-height: 30px;
  align-items: center;
  gap: 5px;
  border: 1px solid rgba(187, 153, 85, 0.2);
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.03);
  color: #d7cdbc;
  cursor: pointer;
  padding: 0 8px;
  font-size: 11px;
}
.preview-actions button:disabled {
  cursor: not-allowed;
  opacity: 0.42;
}
.preview-actions .danger,
.selection-actions .danger {
  color: #ffaaa0;
}
.selection-actions {
  display: grid;
  grid-template-columns: minmax(0, 1fr) repeat(3, 30px);
  align-items: center;
  gap: 4px;
  border-top: 1px solid rgba(187, 153, 85, 0.14);
  padding: 8px 10px;
}
.selection-actions > span {
  overflow: hidden;
  color: #bdb3a2;
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.confirm-backdrop {
  position: fixed;
  z-index: 1200;
  display: grid;
  inset: 0;
  place-items: center;
  background: rgba(5, 7, 10, 0.72);
  padding: 20px;
}
.confirm-dialog {
  width: min(420px, 100%);
  border: 1px solid rgba(230, 118, 101, 0.38);
  border-radius: 8px;
  background: #1b1d22;
  color: #ded4c3;
  padding: 18px;
}
.confirm-dialog h2 {
  margin: 0;
  font-size: 17px;
}
.confirm-dialog p {
  overflow-wrap: anywhere;
  margin: 10px 0;
  color: #a89f8f;
  font-size: 13px;
  line-height: 1.5;
}
.confirm-dialog > div {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
.confirm-dialog button {
  min-height: 34px;
  border: 1px solid rgba(187, 153, 85, 0.24);
  border-radius: 7px;
  background: rgba(255, 255, 255, 0.04);
  color: #ded4c3;
  cursor: pointer;
  padding: 0 12px;
}
.confirm-dialog button.danger {
  border-color: rgba(230, 118, 101, 0.45);
  color: #ffaaa0;
}
.spin {
  animation: spin 900ms linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
@media (max-width: 1100px) {
  .workspace-explorer {
    width: 300px;
  }
}
@media (max-width: 840px) {
  .workspace-explorer:not(.collapsed) {
    position: absolute;
    z-index: 60;
    top: 0;
    right: 0;
    bottom: 0;
    width: min(340px, calc(100vw - 76px));
    box-shadow: -18px 0 44px rgba(0, 0, 0, 0.38);
  }
}
</style>
