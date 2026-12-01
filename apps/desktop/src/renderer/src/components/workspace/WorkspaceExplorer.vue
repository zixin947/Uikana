<script setup lang="ts">
import {
  AlertTriangle,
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
  Search,
  Trash2,
  X
} from '@lucide/vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { storeToRefs } from 'pinia'
import FileChangeReview from '../chat/FileChangeReview.vue'
import { useFileChangesStore } from '../../stores/fileChanges'
import ResizeHandle from '../layout/ResizeHandle.vue'
import { useInterfaceStore } from '../../stores/interface'
import { workspaceReferenceType } from '../../lib/workspaceDrag'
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
  isSearching,
  isTreeLoading,
  mutationError,
  pendingOperation,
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

const ui = useInterfaceStore()
const fileChanges = useFileChangesStore()
const fileScope = ref<'project' | 'session'>('project')
const sessionAttachments = computed(() =>
  Array.from(
    new Map(
      chatStore.activeMessages
        .flatMap((message) => message.attachments ?? [])
        .map((attachment) => [attachment.id || attachment.name, attachment] as const)
    ).values()
  )
)
watch(
  () => ui.explorerDocked,
  (docked) => {
    if (!docked) ui.explorerOpen = false
  }
)
const isOpen = computed({
  get: () => ui.explorerOpen,
  set: (value) => {
    ui.explorerOpen = value
  }
})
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
  if (entry.kind === 'file' && !ui.explorerDocked) isOpen.value = false
}

function dragReference(event: DragEvent, entry: WorkspaceEntry): void {
  event.dataTransfer?.setData(
    workspaceReferenceType,
    JSON.stringify({
      conversationId: activeConversationId.value,
      workspacePath: activeWorkspace.value.workspacePath,
      entry: { kind: entry.kind, path: entry.path, name: entry.name }
    })
  )
  if (event.dataTransfer) event.dataTransfer.effectAllowed = 'copy'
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
  }
}

function clearSearch(): void {
  searchQuery.value = ''
  workspaceFilesStore.searchWorkspace()
}

function rowPadding(row: WorkspaceTreeRow): string {
  return `${8 + Math.min(row.depth, 12) * 14}px`
}

function parentPath(path: string): string {
  const index = path.lastIndexOf('/')
  return index < 0 ? '' : path.slice(0, index)
}
</script>

<template>
  <button
    v-if="isOpen && !ui.explorerDocked"
    class="explorer-backdrop"
    aria-label="关闭工作区文件"
    @click="isOpen = false"
  />
  <aside
    class="workspace-explorer"
    :class="{ collapsed: !isOpen, floating: isOpen && !ui.explorerDocked }"
    :style="{ width: isOpen ? `${ui.preferences.explorerWidth}px` : '44px' }"
    aria-label="工作区文件"
  >
    <ResizeHandle
      v-if="isOpen && ui.explorerDocked"
      v-model="ui.preferences.explorerWidth"
      class="explorer-resizer"
      :min="220"
      :max="Math.min(640, ui.workbenchWidth - 360)"
      :default-value="440"
      label="调整文件列表宽度"
      reverse
    />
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
        <nav class="file-view-tabs" aria-label="工作区面板">
          <button :class="{ active: ui.explorerTab === 'files' }" @click="ui.explorerTab = 'files'">
            <FolderOpen :size="14" />文件</button
          ><button
            :class="{ active: ui.explorerTab === 'changes' }"
            @click="ui.explorerTab = 'changes'"
          >
            文件改动<span v-if="fileChanges.summary.pending">{{
              fileChanges.summary.pending
            }}</span>
          </button>
        </nav>
        <button
          title="新建文件"
          aria-label="新建文件"
          :disabled="!hasWorkspace"
          @click="openCreateForm('file')"
        >
          <Plus :size="15" />
        </button>
        <button
          class="panel-toggle"
          title="折叠工作区文件"
          aria-label="折叠工作区文件"
          @click="togglePanel"
        >
          <ChevronRight :size="16" />
        </button>
      </header>
      <template v-if="ui.explorerTab === 'files'">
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

          <nav class="file-scope-tabs" aria-label="文件范围">
            <button :class="{ active: fileScope === 'project' }" @click="fileScope = 'project'">
              项目文件</button
            ><button :class="{ active: fileScope === 'session' }" @click="fileScope = 'session'">
              会话文件
            </button>
          </nav>
          <p v-if="fileScope === 'project'" class="reference-hint">
            拖动文件或文件夹到输入框以添加引用
          </p>
          <section v-else class="session-attachments">
            <p v-if="!sessionAttachments.length">当前会话没有附件</p>
            <div v-for="attachment in sessionAttachments" :key="attachment.id || attachment.name">
              <File :size="14" /><span>{{ attachment.name }}</span
              ><small>{{ attachment.size }} B</small>
            </div>
            <p v-if="sessionAttachments.length">附件正文预览待后端接口接入。</p>
          </section>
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
            <button type="button" aria-label="取消新建" @click="closeForms">
              <X :size="13" />
            </button>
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

          <section
            v-show="fileScope === 'project'"
            class="browser-panel"
            aria-label="工作区文件列表"
          >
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
                draggable="true"
                role="treeitem"
                tabindex="0"
                :aria-expanded="row.kind === 'directory' ? row.expanded : undefined"
                :style="{ paddingLeft: rowPadding(row) }"
                @dragstart="dragReference($event, row)"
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

          <footer v-if="selectedEntry && fileScope === 'project'" class="selection-actions">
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
    <section v-show="isOpen && ui.explorerTab === 'changes'" class="file-changes-panel">
      <FileChangeReview id="file-change-review" />
      <p v-if="!fileChanges.summary.total && !fileChanges.isLoadingList" class="changes-empty">
        暂无文件改动
      </p>
    </section>
  </aside>
</template>

<style scoped>
.workspace-explorer {
  display: grid;
  width: 300px;
  min-width: 0;
  min-height: 0;
  grid-template-rows: auto auto auto auto minmax(0, 1fr) auto;
  border-left: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  background: var(--ui-bg);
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
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.14);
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
  color: var(--ui-text);
  font-size: 14px;
}
.explorer-header span {
  color: var(--ui-subtle);
  font-size: 11px;
}
button {
  font: inherit;
}
.panel-toggle,
.explorer-toolbar button,
.search-row button,
.entry-row > button,
.selection-actions button {
  display: grid;
  width: 30px;
  height: 30px;
  flex: 0 0 auto;
  place-items: center;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
  padding: 0;
}
.panel-toggle:hover,
.explorer-toolbar button:hover,
.search-row button:hover,
.entry-row > button:hover,
.selection-actions button:hover {
  border-color: rgba(var(--ui-accent-rgb), 0.28);
  background: rgba(var(--ui-accent-rgb), 0.1);
  color: var(--ui-accent);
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
  border: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.025);
  color: var(--ui-subtle);
  padding: 3px 4px 3px 8px;
}
.search-row input,
.search-row select,
.inline-form input {
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  outline: none;
  font-size: 12px;
}
.search-row select {
  max-width: 62px;
  color: var(--ui-muted);
}
.inline-form {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto 28px;
  align-items: center;
  gap: 6px;
  margin: 0 10px 8px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.28);
  border-radius: 8px;
  background: rgba(var(--ui-accent-rgb), 0.07);
  color: var(--ui-accent);
  padding: 6px 7px;
}
.inline-form button {
  min-height: 28px;
  border: 0;
  border-radius: 6px;
  background: rgba(var(--ui-accent-rgb), 0.14);
  color: var(--ui-secondary);
  cursor: pointer;
  padding: 0 8px;
}
.inline-form button:last-child {
  display: grid;
  width: 28px;
  place-items: center;
  padding: 0;
}
.browser-panel {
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
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 4px;
  text-align: left;
}
.entry-row:hover,
.entry-row.selected {
  background: rgba(var(--ui-accent-rgb), 0.09);
}
.entry-row.selected {
  color: var(--ui-text);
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
  color: var(--ui-subtle);
  font-size: 10px;
}
.explorer-state {
  display: grid;
  min-height: 150px;
  place-content: center;
  justify-items: center;
  gap: 7px;
  color: var(--ui-subtle);
  padding: 20px;
  text-align: center;
}
.explorer-state.compact {
  min-height: 86px;
  padding: 12px;
}
.explorer-state.danger {
  color: var(--ui-danger);
}
.explorer-state strong {
  color: var(--ui-text);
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
  background: rgba(var(--ui-accent-rgb), 0.09);
  color: var(--ui-accent);
}
.explorer-error {
  background: rgba(var(--ui-danger-rgb), 0.1);
  color: var(--ui-danger);
}
.selection-actions .danger {
  color: var(--ui-danger);
}
.selection-actions {
  display: grid;
  grid-template-columns: minmax(0, 1fr) repeat(3, 30px);
  align-items: center;
  gap: 4px;
  border-top: 1px solid rgba(var(--ui-accent-rgb), 0.14);
  padding: 8px 10px;
}
.selection-actions > span {
  overflow: hidden;
  color: var(--ui-muted);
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
  background: rgba(var(--ui-text-rgb), 0.72);
  padding: 20px;
}
.confirm-dialog {
  width: min(420px, 100%);
  border: 1px solid rgba(var(--ui-danger-rgb), 0.38);
  border-radius: 8px;
  background: var(--ui-surface);
  color: var(--ui-text);
  padding: 18px;
}
.confirm-dialog h2 {
  margin: 0;
  font-size: 17px;
}
.confirm-dialog p {
  overflow-wrap: anywhere;
  margin: 10px 0;
  color: var(--ui-muted);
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
  border: 1px solid rgba(var(--ui-accent-rgb), 0.24);
  border-radius: 7px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  cursor: pointer;
  padding: 0 12px;
}
.confirm-dialog button.danger {
  border-color: rgba(var(--ui-danger-rgb), 0.45);
  color: var(--ui-danger);
}
.spin {
  animation: spin 900ms linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
.workspace-explorer {
  position: relative;
  flex-shrink: 0;
  background: var(--ui-surface);
  border-color: var(--ui-border);
}
.workspace-explorer.floating {
  position: absolute;
  inset: 0 0 0 auto;
  z-index: 40;
  max-width: calc(100% - 32px);
  box-shadow: var(--ui-shadow);
}
.explorer-backdrop {
  position: absolute;
  inset: 0;
  z-index: 35;
  background: var(--ui-overlay);
  border: 0;
}
.explorer-resizer {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
}

.explorer-header {
  display: flex;
  align-items: center;
  padding: 0 8px;
  height: 40px;
  min-height: 40px;
  gap: 7px;
  border-bottom: 1px solid var(--ui-border);
}
.file-view-tabs {
  display: flex;
  align-items: stretch;
  gap: 8px;
  flex: 1;
  height: 100%;
  min-width: 0;
}
.file-view-tabs button {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 0 7px;
  color: var(--ui-muted);
  border: 0;
  border-bottom: 2px solid transparent;
  border-radius: 0;
  background: transparent;
  font-size: 12px;
  white-space: nowrap;
}
.file-view-tabs button.active {
  color: var(--ui-text);
  border-bottom-color: var(--ui-text);
}
.explorer-header > button {
  border: 0;
  background: transparent;
  color: var(--ui-muted);
  padding: 5px;
}
.explorer-toolbar {
  padding: 6px 10px;
  gap: 8px;
  justify-content: flex-end;
}
.explorer-toolbar button {
  width: 24px;
  height: 24px;
  border: 0;
  background: transparent;
}
.search-row {
  margin: 0 10px 6px;
  background: var(--ui-sidebar);
  border-color: var(--ui-border);
}
.file-scope-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  padding: 0 14px;
}
.file-scope-tabs button {
  border: 0;
  border-bottom: 2px solid transparent;
  border-radius: 0;
  background: transparent;
  color: var(--ui-muted);
  padding: 9px 3px;
  font-size: 12px;
}
.file-scope-tabs button.active {
  border-bottom-color: var(--ui-text);
  color: var(--ui-text);
}
.reference-hint {
  margin: 7px 14px;
  padding-left: 7px;
  border-left: 2px solid var(--ui-subtle);
  color: var(--ui-muted);
  font-size: 10px;
}
.entry-row {
  min-height: 31px;
  font-size: 12px;
}
.entry-row > button {
  opacity: 0;
}
.entry-row:hover > button,
.entry-row > button:focus-visible {
  opacity: 1;
}
.file-changes-panel {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 12px;
}
.changes-empty,
.session-attachments p {
  text-align: center;
  color: var(--ui-muted);
  font-size: 12px;
  padding: 24px 10px;
}
.session-attachments div {
  display: flex;
  gap: 8px;
  padding: 10px 14px;
  font-size: 12px;
}
.session-attachments small {
  margin-left: auto;
  color: var(--ui-subtle);
}

.workspace-explorer {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.workspace-explorer > :not(.browser-panel):not(.file-changes-panel):not(.explorer-resizer) {
  flex-shrink: 0;
}
.browser-panel {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 4px 10px;
}
.reference-hint {
  line-height: 1.6;
}
</style>
