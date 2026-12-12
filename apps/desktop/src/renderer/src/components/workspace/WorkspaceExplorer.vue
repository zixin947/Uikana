<script setup lang="ts">
import {
  AlertTriangle,
  AtSign,
  ChevronRight,
  Copy,
  Ellipsis,
  Eye,
  EyeOff,
  FileDiff,
  FilePlus2,
  FolderOpen,
  FolderPlus,
  FolderSearch,
  GitBranch,
  Globe,
  LayoutGrid,
  LoaderCircle,
  PanelRight,
  Pencil,
  Plus,
  RefreshCcw,
  Search,
  Trash2,
  X
} from '@lucide/vue'
import type { Component } from 'vue'
import ObsidianIcon from '../layout/ObsidianIcon.vue'
import FileIcon from './FileIcon.vue'
import { computed, nextTick, onBeforeUnmount, ref, useTemplateRef, watch } from 'vue'
import { storeToRefs } from 'pinia'
import KernelFiles from '../chat/KernelFiles.vue'
import GitWorkspacePanel from './GitWorkspacePanel.vue'
import VaultWorkspace from '../vault/VaultWorkspace.vue'
import ResizeHandle from '../layout/ResizeHandle.vue'
import { useInterfaceStore, type ExplorerExtraTab, type ExplorerTab } from '../../stores/interface'
import { workspaceReferenceType } from '../../lib/workspaceDrag'
import { treeRowHeight, useTreeWindow } from '../../lib/treeWindow'
import { useDialogFocus } from '../../lib/useDialogFocus'
import { useChatStore } from '../../stores/chat'
import { useWorkspaceFilesStore } from '../../stores/workspaceFiles'
import type {
  WorkspaceEntry,
  WorkspaceEntryKind,
  WorkspaceTreeRow
} from '../../stores/workspaceFiles'

const chatStore = useChatStore()
const workspaceFilesStore = useWorkspaceFilesStore()
const { activeConversationId, activePersistedConversationId, activeWorkspace } =
  storeToRefs(chatStore)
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
const isOpen = computed({
  get: () => ui.explorerOpen,
  set: (value) => {
    ui.explorerOpen = value
  }
})
interface WorkspaceTab {
  id: ExplorerTab
  label: string
  icon: Component
  closable: boolean
}
const tabMeta: Record<ExplorerTab, Omit<WorkspaceTab, 'id' | 'closable'>> = {
  files: { label: '文件', icon: FolderOpen },
  changes: { label: '文件改动', icon: FileDiff },
  git: { label: 'Git', icon: GitBranch },
  vault: { label: 'Obsidian', icon: ObsidianIcon },
  launcher: { label: '新标签页', icon: LayoutGrid }
}
const visibleTabs = computed<WorkspaceTab[]>(() =>
  (['files', 'changes', ...ui.explorerExtraTabs] as ExplorerTab[]).map((id) => ({
    id,
    ...tabMeta[id],
    closable: id !== 'files' && id !== 'changes'
  }))
)
// “+”打开的启动页，选项；Uikana 没有内置终端，改为提供 Git。
const launcherItems = [
  {
    id: 'files',
    title: '文件',
    description: '浏览项目与会话中的文件',
    icon: FolderOpen,
    tone: 'amber',
    open: () => ui.openExplorerTab('files')
  },
  {
    id: 'git',
    title: 'Git',
    description: '提交、推送、拉取与管理分支',
    icon: GitBranch,
    tone: 'orange',
    open: () => ui.openExplorerTab('git')
  },
  {
    id: 'browser',
    title: '浏览器',
    description: '打开内置浏览器页面',
    icon: Globe,
    tone: 'blue',
    open: () => {
      ui.closeExplorerTab('launcher')
      ui.showPage('browser')
    }
  },
  {
    id: 'vault',
    title: 'Obsidian',
    description: '浏览与编辑 Obsidian 笔记',
    icon: ObsidianIcon,
    tone: 'violet',
    open: () => ui.openExplorerTab('vault')
  }
]
const maxDockedWidth = computed(() => Math.min(640, ui.workbenchWidth - 360))
const explorerWidth = computed(() => {
  if (!isOpen.value) return 44
  const savedWidth = ui.preferences.explorerWidth
  return ui.explorerDocked ? Math.min(savedWidth, maxDockedWidth.value) : savedWidth
})
const menu = ref<{
  x: number
  y: number
  entry: WorkspaceEntry | null
  trigger: HTMLElement
} | null>(null)
const menuRef = ref<HTMLElement | null>(null)
const menuNotice = ref('')
// entry 为空表示在列表空白处打开的根目录菜单。
function openMenu(event: MouseEvent | KeyboardEvent, entry: WorkspaceEntry | null): void {
  event.preventDefault()
  selectedEntry.value = entry
  const target = event.currentTarget as HTMLElement
  const trigger = target.closest<HTMLElement>('[role=treeitem]') ?? target
  if (entry) cursor.value = Number(trigger.dataset.treeIndex)
  const rect = target.getBoundingClientRect()
  const fromButton = event.currentTarget instanceof HTMLButtonElement
  const x = event instanceof MouseEvent && !fromButton ? event.clientX : rect.right - 216
  const y = event instanceof MouseEvent && !fromButton ? event.clientY : rect.bottom + 4
  menu.value = {
    trigger,
    x: Math.max(8, Math.min(x, window.innerWidth - 224)),
    y: Math.max(8, Math.min(y, window.innerHeight - 300)),
    entry
  }
  void nextTick(() => menuRef.value?.querySelector<HTMLButtonElement>('button')?.focus())
}
function runMenu(
  action: 'reference' | 'reveal' | 'file' | 'directory' | 'rename' | 'refresh' | 'delete' | 'hidden'
): void {
  const entry = menu.value?.entry ?? null
  closeMenu()
  if (action === 'file' || action === 'directory') openCreateForm(action)
  else if (action === 'refresh') void refreshWorkspaceFiles()
  else if (action === 'hidden') workspaceFilesStore.setIncludeHidden(!includeHidden.value)
  else if (!entry) return
  else if (action === 'reference') handleInsertReference(entry)
  else if (action === 'reveal') void revealEntry(entry)
  else if (action === 'rename') openRenameForm()
  else requestDelete(entry)
}
async function revealEntry(entry: WorkspaceEntry): Promise<void> {
  const version = scopeVersion
  const root = activeWorkspace.value.workspacePath
  if (!root) return
  const target = `${root.replace(/\/+$/, '')}/${entry.path}`
  try {
    if (!(await window.api.workspace.revealPath(target)) && version === scopeVersion)
      menuNotice.value = '文件不存在或无法打开。'
  } catch {
    if (version === scopeVersion) menuNotice.value = '无法在文件夹中显示。'
  }
}
function closeMenu(): void {
  const trigger = menu.value?.trigger
  menu.value = null
  if (trigger?.isConnected) trigger.focus({ preventScroll: true })
}
function menuKey(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault()
    closeMenu()
    return
  }
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  const buttons = [
    ...(menuRef.value?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])
  ]
  const current = buttons.indexOf(document.activeElement as HTMLButtonElement)
  const next =
    event.key === 'Home'
      ? 0
      : event.key === 'End'
        ? buttons.length - 1
        : (current + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
  buttons[next]?.focus()
}
async function copyRelativePath(entry: WorkspaceEntry): Promise<void> {
  const version = scopeVersion
  closeMenu()
  try {
    await navigator.clipboard.writeText(entry.path)
    if (version === scopeVersion) menuNotice.value = '已复制相对路径'
  } catch {
    if (version === scopeVersion) menuNotice.value = '复制失败，请重试。'
  }
}
const diffPath = ref('')
function locateDiff(path: string): void {
  closeMenu()
  diffPath.value = path
  ui.explorerTab = 'changes'
}
const createKind = ref<WorkspaceEntryKind>('file')
const isCreateFormOpen = ref(false)
const isRenameFormOpen = ref(false)
const newEntryName = ref('')
const renameDraft = ref('')
const pendingDeleteEntry = ref<WorkspaceEntry | null>(null)
const isNameInputComposing = ref(false)
const nameInput = useTemplateRef<HTMLInputElement>('nameInput')
watch(nameInput, (input) => input?.focus({ preventScroll: true }), { flush: 'post' })

const hasWorkspace = computed(() => Boolean(activeWorkspace.value.workspacePath))
const accessStatus = computed(() =>
  activeWorkspace.value.missing ? 'missing' : (activeWorkspace.value.accessStatus ?? 'unknown')
)
const isWorkspaceUnavailable = computed(() => ['missing', 'denied'].includes(accessStatus.value))
const canEditWorkspace = computed(
  () => hasWorkspace.value && !isWorkspaceUnavailable.value && accessStatus.value !== 'partial'
)
const canChooseWorkspace = computed(
  () =>
    activeConversationId.value &&
    !chatStore.isSelectingWorkspace &&
    !chatStore.isChangingFolderWorkspace &&
    !chatStore.isGenerating &&
    !chatStore.hasPendingAgentRun
)
const selectedParentPath = computed(() => {
  if (!selectedEntry.value) {
    return ''
  }
  return selectedEntry.value.kind === 'directory'
    ? selectedEntry.value.path
    : parentPath(selectedEntry.value.path)
})
const isSearchMode = computed(() => Boolean(searchQuery.value.trim()))

const filesVisible = computed(() =>
  Boolean(
    activePersistedConversationId.value &&
    chatStore.visibleConversationId &&
    hasWorkspace.value &&
    !isWorkspaceUnavailable.value &&
    isOpen.value &&
    ui.explorerTab === 'files' &&
    fileScope.value === 'project'
  )
)
const workspaceScope = [
  activePersistedConversationId,
  () => activeWorkspace.value.workspaceId,
  () => activeWorkspace.value.workspacePath,
  isWorkspaceUnavailable
] as const
let scopeVersion = 0
const rows = computed<WorkspaceTreeRow[]>(() =>
  isSearchMode.value
    ? searchResults.value.map((entry, index, results) => ({
        ...entry,
        depth: 0,
        position: index + 1,
        siblings: results.length,
        expanded: false,
        loading: false
      }))
    : treeRows.value
)
const { windowRows, cursor, scroll, focusRow, reset } = useTreeWindow(rows, isSearchMode)
const deleteDialog = ref<HTMLElement | null>(null)
useDialogFocus(
  deleteDialog,
  computed(() => !!pendingDeleteEntry.value),
  cancelDelete
)

watch(
  workspaceScope,
  ([id], previous) => {
    scopeVersion++
    workspaceFilesStore.activateConversation(
      id,
      previous.length > 0 || isWorkspaceUnavailable.value
    )
    reset()
    closeForms()
    pendingDeleteEntry.value = null
    menu.value = null
    menuNotice.value = ''
    diffPath.value = ''
  },
  { immediate: true }
)

watch(canEditWorkspace, (allowed) => {
  if (allowed) return
  closeForms()
  pendingDeleteEntry.value = null
})

watch(
  [...workspaceScope, filesVisible, isSearchMode],
  () => {
    workspaceFilesStore.setTreeVisible(filesVisible.value && !isSearchMode.value)
    if (!filesVisible.value) {
      menu.value = null
      pendingDeleteEntry.value = null
    }
  },
  { immediate: true }
)

onBeforeUnmount(() => {
  scopeVersion++
  workspaceFilesStore.setTreeVisible(false)
})

async function refreshWorkspaceFiles(): Promise<void> {
  const version = scopeVersion
  await chatStore.checkWorkspaceAccess(activePersistedConversationId.value)
  if (version !== scopeVersion || !filesVisible.value) return
  await workspaceFilesStore.refreshTree()
  if (version === scopeVersion && isSearchMode.value && filesVisible.value)
    await workspaceFilesStore.searchWorkspace()
}

const searchQueued = ref(false)
watch(
  [searchQuery, searchKind, includeHidden, filesVisible],
  ([query], _, cleanup) => {
    if (!query.trim() || !filesVisible.value || isSearching.value || searchResults.value.length)
      return
    searchQueued.value = true
    const timer = window.setTimeout(() => {
      searchQueued.value = false
      if (!isSearching.value) void workspaceFilesStore.searchWorkspace()
    }, 260)
    cleanup(() => {
      window.clearTimeout(timer)
      searchQueued.value = false
    })
  },
  { immediate: true }
)

function togglePanel(): void {
  isOpen.value = !isOpen.value
}

let pressedPath = ''
function sameTarget(event: MouseEvent, row: WorkspaceTreeRow): boolean {
  return !event.detail || (event.detail === 1 && row.path === pressedPath)
}

function rowKey(event: KeyboardEvent, row: WorkspaceTreeRow, index: number): void {
  if (event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return
  if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
    openMenu(event, row)
    return
  }
  const list = rows.value
  switch (event.key) {
    case 'Home':
      focusRow(0)
      break
    case 'End':
      focusRow(list.length - 1)
      break
    case 'ArrowUp':
    case 'ArrowDown':
      focusRow(index + (event.key === 'ArrowUp' ? -1 : 1))
      break
    case 'ArrowRight':
      if (isSearchMode.value || row.kind !== 'directory') return
      if (!row.expanded) void workspaceFilesStore.toggleDirectory(row)
      else if (list[index + 1]?.depth > row.depth) focusRow(index + 1)
      break
    case 'ArrowLeft':
      if (isSearchMode.value) return
      if (row.expanded) void workspaceFilesStore.toggleDirectory(row)
      else if (row.depth) {
        const parent = parentPath(row.path)
        focusRow(list.findIndex((item) => item.path === parent))
      }
      break
    case 'Enter':
    case ' ':
      if (!event.repeat) void handleTreeEntry(row)
      break
    default:
      return
  }
  event.preventDefault()
}

async function handleTreeEntry(entry: WorkspaceEntry): Promise<void> {
  const version = scopeVersion
  await workspaceFilesStore.selectWorkspaceEntry(entry)
  if (version === scopeVersion && entry.kind === 'file' && !ui.explorerDocked) isOpen.value = false
}

function dragReference(event: DragEvent, entry: WorkspaceEntry): void {
  const source = event.currentTarget as HTMLElement
  source.focus({ preventScroll: true })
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
  if (!canEditWorkspace.value) return
  createKind.value = kind
  newEntryName.value = ''
  isRenameFormOpen.value = false
  isCreateFormOpen.value = true
}

async function submitCreate(): Promise<void> {
  if (!canEditWorkspace.value || isNameInputComposing.value || !newEntryName.value.trim()) {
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
  if (!canEditWorkspace.value) return
  if (!selectedEntry.value) {
    return
  }
  renameDraft.value = selectedEntry.value.name
  isCreateFormOpen.value = false
  isRenameFormOpen.value = true
}

async function submitRename(): Promise<void> {
  if (
    !canEditWorkspace.value ||
    isNameInputComposing.value ||
    !selectedEntry.value ||
    !renameDraft.value.trim()
  ) {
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
  isNameInputComposing.value = false
  isCreateFormOpen.value = false
  isRenameFormOpen.value = false
  newEntryName.value = ''
  renameDraft.value = ''
}

function requestDelete(entry: WorkspaceEntry): void {
  if (!canEditWorkspace.value) return
  pendingDeleteEntry.value = entry
}

function cancelDelete(): void {
  if (pendingOperation.value) return
  pendingDeleteEntry.value = null
  const version = scopeVersion
  void nextTick(() => {
    if (
      version === scopeVersion &&
      filesVisible.value &&
      !pendingDeleteEntry.value &&
      document.activeElement === document.body
    )
      focusRow(cursor.value)
  })
}

async function confirmDelete(): Promise<void> {
  const entry = pendingDeleteEntry.value
  if (!entry || pendingOperation.value || !canEditWorkspace.value) return
  const deleted = await workspaceFilesStore.deleteEntry(entry)
  if (deleted && pendingDeleteEntry.value === entry) cancelDelete()
}

function clearSearch(): void {
  searchQuery.value = ''
}

function rowPadding(row: WorkspaceTreeRow): string {
  return `${16 + Math.min(row.depth, 12) * 16}px`
}

function formatSize(size: number): string {
  return size < 1024 ? `${size} B` : `${(size / 1024).toFixed(1)} KB`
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
    :style="{ width: `${explorerWidth}px` }"
    aria-label="工作区文件"
  >
    <ResizeHandle
      v-if="isOpen && ui.explorerDocked"
      v-model="ui.preferences.explorerWidth"
      class="explorer-resizer"
      :min="220"
      :max="maxDockedWidth"
      :default-value="440"
      label="调整文件列表宽度"
      reverse
    />
    <button
      v-if="!isOpen"
      class="collapsed-toggle"
      type="button"
      title="展开右侧工作区"
      aria-label="展开右侧工作区"
      @click="togglePanel"
    >
      <PanelRight :size="16" />
    </button>

    <template v-else>
      <header class="explorer-header" data-window-drag>
        <nav class="workspace-tabs" role="tablist" aria-label="右侧工作区">
          <button
            v-for="tab in visibleTabs"
            :key="tab.id"
            type="button"
            role="tab"
            class="workspace-tab"
            :class="{ active: ui.explorerTab === tab.id, closable: tab.closable }"
            :aria-selected="ui.explorerTab === tab.id"
            @click="ui.explorerTab = tab.id"
          >
            <component :is="tab.icon" class="tab-icon" />
            <span class="tab-label">{{ tab.label }}</span>
            <span
              v-if="tab.closable"
              class="tab-close"
              role="button"
              tabindex="-1"
              :aria-label="`关闭${tab.label}标签`"
              @click.stop="ui.closeExplorerTab(tab.id as ExplorerExtraTab)"
            >
              <X :size="12" />
            </span>
          </button>
        </nav>
        <button
          class="header-action"
          type="button"
          title="新建右侧工作区标签"
          aria-label="新建右侧工作区标签"
          @click="ui.explorerTab = 'launcher'"
        >
          <Plus :size="16" />
        </button>
        <button
          class="header-action"
          type="button"
          title="折叠右侧工作区"
          aria-label="折叠右侧工作区"
          @click="togglePanel"
        >
          <PanelRight :size="16" />
        </button>
      </header>

      <section
        v-if="ui.explorerTab === 'launcher'"
        class="workspace-launcher"
        aria-label="新建标签页"
      >
        <LayoutGrid class="launcher-mark" :size="56" :stroke-width="1.25" aria-hidden="true" />
        <button
          v-for="item in launcherItems"
          :key="item.id"
          type="button"
          class="launcher-card"
          @click="item.open()"
        >
          <span class="launcher-icon" :class="item.tone"><component :is="item.icon" /></span>
          <span class="launcher-copy">
            <strong>{{ item.title }}</strong>
            <small>{{ item.description }}</small>
          </span>
        </button>
      </section>

      <div v-if="ui.explorerTab === 'files'" class="files-pane">
        <div class="file-search">
          <Search :size="15" />
          <input
            v-model="searchQuery"
            type="search"
            placeholder="搜索文件..."
            aria-label="搜索文件"
            :disabled="!filesVisible"
          />
          <button v-if="searchQuery" type="button" aria-label="清除搜索" @click="clearSearch">
            <X :size="13" />
          </button>
        </div>
        <nav class="file-scope-tabs" role="tablist" aria-label="文件来源">
          <button
            type="button"
            role="tab"
            :class="{ active: fileScope === 'project' }"
            :aria-selected="fileScope === 'project'"
            @click="fileScope = 'project'"
          >
            {{
              activeWorkspace.bindingMode === 'project' && hasWorkspace ? '项目文件' : '工作文件夹'
            }}
          </button>
          <button
            type="button"
            role="tab"
            :class="{ active: fileScope === 'session' }"
            :aria-selected="fileScope === 'session'"
            @click="fileScope = 'session'"
          >
            会话文件
          </button>
        </nav>

        <section v-if="fileScope === 'session'" class="session-attachments">
          <p v-if="!sessionAttachments.length" class="files-empty">当前会话没有附件</p>
          <div
            v-for="attachment in sessionAttachments"
            :key="attachment.id || attachment.name"
            class="tree-row static"
          >
            <span class="row-chevron-spacer" />
            <FileIcon :name="attachment.name" />
            <span class="row-name">{{ attachment.name }}</span>
            <small class="row-meta">{{ formatSize(attachment.size) }}</small>
          </div>
        </section>
        <div v-else-if="!hasWorkspace" class="explorer-state">
          <FolderOpen :size="28" />
          <strong>尚未选择工作文件夹</strong>
          <p>当前会话使用隔离的只读目录。</p>
          <button
            type="button"
            :disabled="!canChooseWorkspace"
            @click="chatStore.selectWorkspace()"
          >
            选择工作文件夹
          </button>
        </div>

        <div v-else-if="isWorkspaceUnavailable" class="explorer-state danger">
          <AlertTriangle :size="28" />
          <strong>{{
            accessStatus === 'missing' ? '工作文件夹不存在' : '没有文件访问权限'
          }}</strong>
          <p :title="activeWorkspace.workspacePath || undefined" class="unavailable-path">
            {{ activeWorkspace.workspacePath }}
          </p>
          <p v-if="accessStatus === 'denied'">请在 macOS「隐私与安全性」中授权后重新检测。</p>
          <div class="recovery-actions">
            <button
              type="button"
              :disabled="!canChooseWorkspace"
              @click="chatStore.selectWorkspace()"
            >
              重新选择
            </button>
            <button
              type="button"
              :disabled="chatStore.isCheckingWorkspaceAccess"
              @click="chatStore.checkWorkspaceAccess()"
            >
              重新检测
            </button>
          </div>
        </div>

        <template v-else>
          <p v-if="accessStatus === 'partial'" class="access-warning" role="status">
            工作文件夹当前为只读。
          </p>

          <form v-if="isCreateFormOpen" class="inline-form" @submit.prevent="submitCreate">
            <FilePlus2 v-if="createKind === 'file'" :size="14" />
            <FolderPlus v-else :size="14" />
            <input
              ref="nameInput"
              v-model="newEntryName"
              :placeholder="createKind === 'file' ? '文件名' : '目录名'"
              :aria-label="createKind === 'file' ? '新文件名' : '新目录名'"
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
              ref="nameInput"
              v-model="renameDraft"
              aria-label="新名称"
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
            ref="panel"
            class="browser-panel"
            aria-label="工作区文件列表"
            role="tree"
            tabindex="-1"
            @scroll.passive="scroll"
            @contextmenu="openMenu($event, null)"
          >
            <p class="reference-hint">支持拖拽文件或文件夹到输入框，实现引用</p>
            <div
              ref="treeBody"
              class="tree-rows"
              role="presentation"
              :style="{ height: `${rows.length * treeRowHeight}px` }"
            >
              <div
                v-for="{ row, index, slot } in windowRows"
                :key="slot"
                class="tree-row"
                :class="{
                  selected: selectedEntry?.path === row.path,
                  'search-result': isSearchMode
                }"
                draggable="true"
                role="treeitem"
                :data-tree-index="index"
                :tabindex="cursor === index ? 0 : -1"
                :aria-selected="selectedEntry?.path === row.path"
                :aria-level="row.depth + 1"
                :aria-posinset="row.position"
                :aria-setsize="row.siblings"
                :aria-expanded="
                  !isSearchMode && row.kind === 'directory' ? row.expanded : undefined
                "
                :style="{ top: `${index * treeRowHeight}px`, paddingLeft: rowPadding(row) }"
                @focusin="cursor = index"
                @pointerdown="pressedPath = row.path"
                @dragstart="dragReference($event, row)"
                @contextmenu.stop="openMenu($event, row)"
                @keydown.self="rowKey($event, row, index)"
                @click="sameTarget($event, row) && handleTreeEntry(row)"
              >
                <span class="row-hover" aria-hidden="true" />
                <template v-if="!isSearchMode">
                  <LoaderCircle v-if="row.loading" class="row-chevron spin" :size="14" />
                  <ChevronRight
                    v-else-if="row.kind === 'directory'"
                    class="row-chevron"
                    :class="{ open: row.expanded }"
                    :size="14"
                  />
                  <span v-else class="row-chevron-spacer" />
                </template>
                <FileIcon
                  :name="row.name"
                  :directory="row.kind === 'directory'"
                  :open="row.kind === 'directory' && row.expanded"
                />
                <span class="row-name" :title="row.path">{{ row.name }}</span>
                <small v-if="isSearchMode" class="row-meta" :title="row.path">{{
                  parentPath(row.path)
                }}</small>
                <button
                  type="button"
                  class="row-more"
                  tabindex="-1"
                  title="更多操作"
                  aria-label="更多操作"
                  @click.stop="sameTarget($event, row) && openMenu($event, row)"
                >
                  <Ellipsis :size="14" />
                </button>
              </div>
            </div>
            <div v-if="!rows.length" class="explorer-state compact">
              <template v-if="isSearchMode ? isSearching || searchQueued : isTreeLoading">
                <LoaderCircle class="spin" :size="22" />
                <p>{{ isSearchMode ? '正在搜索...' : '正在读取文件树...' }}</p>
              </template>
              <p v-else>{{ isSearchMode ? '没有匹配的文件或目录。' : '工作区为空。' }}</p>
            </div>
            <p v-if="isSearchMode ? searchTruncated : truncatedPaths.length" class="truncated-note">
              {{
                isSearchMode
                  ? '搜索结果已达到上限，请缩小关键词范围。'
                  : '目录内容已截断，可使用搜索定位更多文件。'
              }}
            </p>
          </section>
        </template>
      </div>
    </template>

    <p v-if="menuNotice" class="menu-notice" role="status">{{ menuNotice }}</p>
    <Teleport to="body">
      <div
        v-if="menu"
        class="tree-menu-scrim"
        @click.self="closeMenu"
        @contextmenu.prevent="closeMenu"
      >
        <div
          ref="menuRef"
          class="tree-context-menu"
          role="menu"
          aria-label="文件操作"
          :style="{ left: `${menu.x}px`, top: `${menu.y}px` }"
          @keydown="menuKey"
        >
          <template v-if="menu.entry">
            <button type="button" role="menuitem" @click="runMenu('reference')">
              <AtSign :size="14" />引用到 Agent
            </button>
            <button type="button" role="menuitem" @click="runMenu('reveal')">
              <FolderSearch :size="14" />在文件夹中显示
            </button>
            <button type="button" role="menuitem" @click="copyRelativePath(menu.entry)">
              <Copy :size="14" />复制相对路径
            </button>
            <button
              v-if="menu.entry.kind === 'file'"
              type="button"
              role="menuitem"
              @click="locateDiff(menu.entry.path)"
            >
              <FileDiff :size="14" />查看文件改动
            </button>
            <hr />
            <template v-if="menu.entry.kind === 'directory'">
              <button
                type="button"
                role="menuitem"
                :disabled="!canEditWorkspace"
                @click="runMenu('file')"
              >
                <FilePlus2 :size="14" />新建文件
              </button>
              <button
                type="button"
                role="menuitem"
                :disabled="!canEditWorkspace"
                @click="runMenu('directory')"
              >
                <FolderPlus :size="14" />新建文件夹
              </button>
            </template>
            <button
              type="button"
              role="menuitem"
              :disabled="!canEditWorkspace"
              @click="runMenu('rename')"
            >
              <Pencil :size="14" />重命名
            </button>
            <button
              class="danger"
              type="button"
              role="menuitem"
              :disabled="!canEditWorkspace"
              @click="runMenu('delete')"
            >
              <Trash2 :size="14" />删除…
            </button>
          </template>
          <template v-else>
            <button
              type="button"
              role="menuitem"
              :disabled="!canEditWorkspace"
              @click="runMenu('file')"
            >
              <FilePlus2 :size="14" />新建文件
            </button>
            <button
              type="button"
              role="menuitem"
              :disabled="!canEditWorkspace"
              @click="runMenu('directory')"
            >
              <FolderPlus :size="14" />新建文件夹
            </button>
            <button type="button" role="menuitem" @click="runMenu('hidden')">
              <EyeOff v-if="includeHidden" :size="14" /><Eye v-else :size="14" />{{
                includeHidden ? '隐藏点文件' : '显示隐藏文件'
              }}
            </button>
            <button type="button" role="menuitem" @click="runMenu('refresh')">
              <RefreshCcw :size="14" />刷新文件树
            </button>
          </template>
        </div>
      </div>
      <div v-if="pendingDeleteEntry" class="confirm-backdrop">
        <section
          ref="deleteDialog"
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
            <button type="button" :disabled="Boolean(pendingOperation)" @click="cancelDelete">
              取消
            </button>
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
    <section v-if="isOpen && ui.explorerTab === 'changes'" class="file-changes-panel">
      <KernelFiles
        id="file-change-review"
        :conversation-id="activeConversationId"
        :requested-path="diffPath"
        :revision="chatStore.activeAgentRuns[0]?.finishedAt ?? 0"
        :busy="chatStore.isGenerating || chatStore.hasPendingAgentRun"
        :workspace-path="activeWorkspace.workspacePath"
      />
    </section>
    <GitWorkspacePanel
      v-if="isOpen && ui.explorerTab === 'git'"
      :key="`${activeConversationId}:${activeWorkspace.workspacePath ?? ''}`"
      :conversation-id="activeConversationId"
      :workspace="hasWorkspace"
    />
    <VaultWorkspace
      v-if="isOpen && ui.explorerTab === 'vault'"
      :view-key="'chat:' + activeConversationId"
      compact
    />
  </aside>
</template>

<style scoped>
.tree-menu-scrim {
  position: fixed;
  inset: 0;
  z-index: 350;
}
.tree-context-menu {
  position: absolute;
  width: 216px;
  padding: 5px;
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  background: var(--ui-elevated);
  box-shadow: var(--ui-shadow);
  color: var(--ui-text);
}
.tree-context-menu header {
  font-size: 11px;
  color: var(--ui-subtle);
  padding: 7px 9px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tree-context-menu button {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  padding: 8px 9px;
  border: 0;
  border-radius: 6px;
  background: none;
  color: inherit;
  font: inherit;
  font-size: 12px;
  text-align: left;
  cursor: pointer;
}
.tree-context-menu button:hover,
.tree-context-menu button:focus-visible {
  background: var(--ui-hover);
}
.tree-context-menu button.danger {
  color: var(--ui-danger);
}
.tree-context-menu hr {
  margin: 4px;
  border: 0;
  border-top: 1px solid var(--ui-border);
}
.menu-notice {
  margin: 0;
  padding: 6px 10px;
  color: var(--ui-muted);
  font-size: 11px;
}
.inline-form input {
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  outline: none;
  font-size: 12px;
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
.explorer-state .unavailable-path {
  max-width: 100%;
  overflow: hidden;
  color: var(--ui-subtle);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.recovery-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px;
}
.explorer-state button {
  padding: 5px 8px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  color: var(--ui-text);
  background: var(--ui-surface);
  cursor: pointer;
}
.explorer-state button:hover:enabled {
  background: var(--ui-hover);
}
.explorer-state button:disabled {
  color: var(--ui-subtle);
  cursor: default;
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
.confirm-backdrop {
  position: fixed;
  z-index: 1200;
  display: grid;
  inset: 0;
  place-items: center;
  background: var(--ui-overlay);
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
  container-type: inline-size;
  position: relative;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  min-width: 0;
  min-height: 0;
  border-left: 1px solid var(--ui-border);
  background: var(--ui-surface);
  overflow: hidden;
}
.workspace-explorer
  > :not(.explorer-header):not(.explorer-resizer):not(.menu-notice):not(.collapsed-toggle) {
  flex: 1 1 0;
  min-height: 0;
}
.workspace-explorer.collapsed {
  width: 44px !important;
  align-items: center;
  padding-top: 7px;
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
button {
  font: inherit;
}
.collapsed-toggle,
.header-action {
  display: grid;
  flex: none;
  width: 28px;
  height: 28px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
  cursor: pointer;
}
.collapsed-toggle:hover,
.header-action:hover {
  background: rgba(var(--ui-text-rgb), 0.07);
  color: var(--ui-text);
}

/* 顶部标签栏，支持在文件、笔记与 Git 面板间切换。 */
.explorer-header {
  display: flex;
  flex: none;
  align-items: center;
  gap: 4px;
  min-height: 44px;
  padding: 8px 8px 6px 10px;
}
.workspace-tabs {
  display: flex;
  flex: 1;
  min-width: 0;
  align-items: center;
  gap: 2px;
  overflow-x: auto;
  scrollbar-width: none;
}
.workspace-tab {
  position: relative;
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.8);
  font-size: 14px;
  white-space: nowrap;
  cursor: pointer;
}
.workspace-tab:hover {
  background: rgba(var(--ui-text-rgb), 0.05);
  color: var(--ui-text);
}
.workspace-tab.active {
  background: rgba(var(--ui-text-rgb), 0.08);
  color: var(--ui-text);
}
.tab-icon {
  width: 15px;
  height: 15px;
  flex: none;
}
.workspace-tab.closable {
  padding-right: 6px;
}
.tab-close {
  display: grid;
  width: 18px;
  height: 18px;
  place-items: center;
  border-radius: 5px;
  color: rgba(var(--ui-text-rgb), 0.45);
  opacity: 0;
}
.workspace-tab:hover .tab-close,
.workspace-tab.active .tab-close {
  opacity: 1;
}
.tab-close:hover {
  background: rgba(var(--ui-text-rgb), 0.1);
  color: var(--ui-text);
}

/* 新建标签页 */
.workspace-launcher {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  overflow: auto;
  padding: 48px 20px 24px;
}
.launcher-mark {
  margin-bottom: 14px;
  color: rgba(var(--ui-text-rgb), 0.18);
}
.launcher-card {
  display: flex;
  width: 100%;
  max-width: 420px;
  align-items: center;
  gap: 14px;
  padding: 14px 16px;
  border: 0;
  border-radius: 16px;
  background: rgba(var(--ui-text-rgb), 0.025);
  box-shadow: inset 0 0 0 1px var(--ui-border);
  color: var(--ui-text);
  text-align: left;
  cursor: pointer;
  transition: background 120ms ease;
}
.launcher-card:hover {
  background: rgba(var(--ui-text-rgb), 0.06);
}
.launcher-icon {
  display: grid;
  width: 40px;
  height: 40px;
  flex: none;
  place-items: center;
  border-radius: 12px;
}
.launcher-icon :deep(svg) {
  width: 22px;
  height: 22px;
}
.launcher-icon.amber {
  background: rgba(245, 158, 11, 0.12);
  color: #d97706;
}
.launcher-icon.orange {
  background: rgba(249, 115, 22, 0.12);
  color: #ea580c;
}
.launcher-icon.blue {
  background: rgba(59, 130, 246, 0.12);
  color: #2563eb;
}
.launcher-icon.violet {
  background: rgba(139, 92, 246, 0.12);
  color: #7c3aed;
}
.launcher-copy {
  display: grid;
  min-width: 0;
  gap: 3px;
}
.launcher-copy strong {
  font-size: 14px;
  font-weight: 600;
}
.launcher-copy small {
  color: var(--ui-muted);
  font-size: 12px;
}

/* 文件标签页 */
.files-pane {
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.files-pane > * {
  flex: none;
}
.files-pane > .browser-panel,
.files-pane > .session-attachments {
  flex: 1 1 0;
  min-height: 0;
  overflow: auto;
}
.file-search {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  margin: 2px 12px 6px;
  padding: 0 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: rgba(var(--ui-text-rgb), 0.45);
}
.file-search:focus-within {
  border-color: rgba(var(--ui-accent-rgb), 0.4);
}
.file-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  font-size: 14px;
  outline: none;
}
.file-search input::-webkit-search-cancel-button {
  display: none;
}
.file-search input:disabled {
  cursor: not-allowed;
}
.file-search button {
  display: grid;
  place-items: center;
  padding: 2px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.file-scope-tabs {
  display: flex;
  border-bottom: 1px solid var(--ui-border);
}
.file-scope-tabs button {
  position: relative;
  flex: 1;
  height: 32px;
  border: 0;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.55);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}
.file-scope-tabs button:hover {
  color: var(--ui-text);
}
.file-scope-tabs button.active {
  color: var(--ui-text);
}
.file-scope-tabs button.active::after {
  position: absolute;
  right: 20%;
  bottom: -1px;
  left: 20%;
  height: 2px;
  border-radius: 2px;
  background: var(--ui-text);
  content: '';
}
.reference-hint {
  margin: 10px 16px 6px;
  padding-left: 8px;
  border-left: 2px solid rgba(var(--ui-accent-rgb), 0.4);
  color: rgba(var(--ui-text-rgb), 0.75);
  font-size: 13px;
  line-height: 1.5;
}
.browser-panel {
  position: relative;
  overflow-anchor: none;
}
.tree-rows {
  position: relative;
}
.tree-rows > .tree-row {
  position: absolute;
  inset-inline: 0;
}
.tree-row:focus-visible .row-hover {
  outline: 2px solid var(--ui-text);
  outline-offset: -2px;
}
.browser-panel,
.session-attachments {
  padding: 0 0 10px;
}
.session-attachments {
  padding-top: 6px;
}
.files-empty {
  margin: 0;
  padding: 28px 16px;
  color: var(--ui-subtle);
  font-size: 13px;
  text-align: center;
}

/* 文件树行：悬停时显示圆角胶囊背景。 */
.tree-row {
  position: relative;
  display: flex;
  height: 32px;
  align-items: center;
  gap: 4px;
  padding: 0 14px 0 16px;
  color: var(--ui-text);
  font-size: 14px;
  outline: none;
  cursor: pointer;
  user-select: none;
}
.tree-row > :not(.row-hover) {
  position: relative;
}
.row-hover {
  position: absolute;
  inset: 0 8px;
  border-radius: 17px;
  pointer-events: none;
}
.tree-row:hover .row-hover,
.tree-row:focus-visible .row-hover {
  background: rgba(var(--ui-text-rgb), 0.05);
}
.tree-row.selected .row-hover {
  background: rgba(var(--ui-text-rgb), 0.09);
}
.tree-row.static {
  cursor: default;
}
.row-chevron {
  flex: none;
  color: rgba(var(--ui-text-rgb), 0.45);
  transition: transform 120ms ease;
}
.row-chevron.open {
  transform: rotate(90deg);
}
.row-chevron.spin {
  transition: none;
}
.row-chevron-spacer {
  width: 14px;
  flex: none;
}
.tree-row :deep(.file-icon) {
  margin-right: 2px;
}
.row-name {
  min-width: 0;
  flex: 0 1 auto;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.row-meta {
  min-width: 0;
  flex: 1 1 0;
  overflow: hidden;
  margin-left: 6px;
  color: var(--ui-subtle);
  font-size: 12px;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.row-more {
  display: grid;
  width: 24px;
  height: 24px;
  flex: none;
  place-items: center;
  margin-left: auto;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.55);
  cursor: pointer;
  opacity: 0;
}
.tree-row:hover .row-more,
.tree-row:focus-within .row-more,
.tree-row.selected .row-more {
  opacity: 1;
}
.row-more:hover {
  background: rgba(var(--ui-text-rgb), 0.08);
  color: var(--ui-text);
}

.file-changes-panel {
  overflow: auto;
}
</style>
