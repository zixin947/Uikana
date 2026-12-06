<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Folder,
  FolderOpen,
  MoreHorizontal,
  Plus,
  Trash2,
  Search,
  Archive,
  Pin,
  ShieldAlert,
  ChevronsDownUp,
  ChevronsUpDown
} from '@lucide/vue'
import { storeToRefs } from 'pinia'
import type { Conversation, ConversationFolder } from '../stores/chat'
import { useChatStore } from '../stores/chat'
import { useInterfaceStore } from '../stores/interface'
import { useConversationPreferencesStore } from '../stores/conversationPreferences'
import { useServicesStore } from '../stores/services'

interface FolderGroup {
  folder: ConversationFolder
  conversations: Conversation[]
  activeTime: number
  isCollapsed: boolean
}

const collapsedFolderStorageKey = 'uikana.sidebar.collapsedFolderIds'

const chatStore = useChatStore()
const ui = useInterfaceStore()
const preferences = useConversationPreferencesStore()
const services = useServicesStore()

const { activeConversationId, chatHistoryError, conversations, folders } = storeToRefs(chatStore)

const editingConversationId = ref('')
const editingTitle = ref('')
const editingFolderId = ref('')
const editingFolderName = ref('')
const isCreatingFolder = ref(false)
const isOpeningProject = ref(false)
const newFolderName = ref('')
const openConversationMenuId = ref('')
const openFolderMenuId = ref('')
const isNamingComposing = ref(false)
const draggingConversationId = ref('')
const dragOverFolderId = ref<string | null | undefined>(undefined)
const pendingDeleteConversation = ref<Conversation | null>(null)
const pendingDeleteFolder = ref<ConversationFolder | null>(null)
const collapsedFolderIds = ref<Set<string>>(readCollapsedFolderIds())
const conversationMenu = ref<HTMLElement | null>(null)
const menuPosition = ref({ x: 0, y: 0 })
const menuConversation = computed(() =>
  conversations.value.find((item) => item.id === openConversationMenuId.value)
)
const visibleConversations = computed(() =>
  conversations.value.filter((item) => !preferences.has('archived', item.id))
)
const archivedCount = computed(() => conversations.value.length - visibleConversations.value.length)
const activity = ref<Record<string, { running: boolean; approvals: number }>>({})
let activityTimer: ReturnType<typeof setInterval> | undefined
let activityRead: AbortController | undefined

const activeFolderId = computed(() => {
  return (
    conversations.value.find((conversation) => conversation.id === activeConversationId.value)
      ?.folderId ?? null
  )
})

const folderGroups = computed<FolderGroup[]>(() => {
  return folders.value
    .map((folder) => {
      const folderConversations = sortConversations(
        visibleConversations.value.filter((conversation) => conversation.folderId === folder.id)
      )
      const childActiveTime = Math.max(
        0,
        ...folderConversations.map((conversation) => conversation.updatedAt)
      )

      return {
        folder,
        conversations: folderConversations,
        activeTime: Math.max(folder.updatedAt, childActiveTime),
        isCollapsed: collapsedFolderIds.value.has(folder.id)
      }
    })
    .sort((first, second) => sortByTimeThenId(first, second))
})

const ungroupedConversations = computed(() => {
  return sortConversations(
    visibleConversations.value.filter((conversation) => !conversation.folderId)
  )
})

watch(
  collapsedFolderIds,
  (ids) => {
    try {
      window.localStorage.setItem(collapsedFolderStorageKey, JSON.stringify([...ids]))
    } catch {
      /* 折叠状态继续用于当前窗口。 */
    }
  },
  { deep: true }
)

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  document.addEventListener('keydown', handleDocumentKeydown)
  activityTimer = setInterval(() => {
    if (!document.hidden) void loadActivity()
  }, 4000)
  void loadActivity()
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  document.removeEventListener('keydown', handleDocumentKeydown)
  clearInterval(activityTimer)
  activityRead?.abort()
})

async function loadActivity(): Promise<void> {
  if (!services.canLoadBusinessData || activityRead) return
  const controller = new AbortController()
  activityRead = controller
  try {
    const response = await fetch('http://127.0.0.1:8000/api/v1/workbench/activity', {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(3000)])
    })
    if (response.ok && !controller.signal.aborted) activity.value = await response.json()
  } catch {
    /* 下一次状态读取会重试。 */
  } finally {
    if (activityRead === controller) activityRead = undefined
  }
}

function isRunning(id: string): boolean {
  return (
    (id === activeConversationId.value && chatStore.isGenerating) ||
    activity.value[id]?.running === true
  )
}

function approvalsWaiting(id: string): number {
  if (id === activeConversationId.value) {
    const pending = chatStore.activeApprovals.filter((item) => item.status === 'pending').length
    if (pending) return pending
  }
  return activity.value[id]?.approvals ?? 0
}

function readCollapsedFolderIds(): Set<string> {
  try {
    const rawValue = window.localStorage.getItem(collapsedFolderStorageKey)
    const parsedValue = rawValue ? (JSON.parse(rawValue) as unknown) : []

    return new Set(
      Array.isArray(parsedValue)
        ? parsedValue.filter((value): value is string => typeof value === 'string')
        : []
    )
  } catch {
    return new Set()
  }
}

function sortConversations(items: Conversation[]): Conversation[] {
  return [...items].sort((first, second) => {
    const pinned =
      Number(preferences.has('pinned', second.id)) - Number(preferences.has('pinned', first.id))
    if (pinned) return pinned
    if (first.updatedAt !== second.updatedAt) {
      return second.updatedAt - first.updatedAt
    }

    return first.id.localeCompare(second.id)
  })
}

function sortByTimeThenId(first: FolderGroup, second: FolderGroup): number {
  if (first.activeTime !== second.activeTime) {
    return second.activeTime - first.activeTime
  }

  return first.folder.id.localeCompare(second.folder.id)
}

function getFolderMeta(group: FolderGroup): string {
  if (!group.folder.workspacePath) return '空白项目'
  if (group.folder.missing) return '目录缺失'
  if (group.folder.accessStatus === 'denied') return '无访问权限'
  if (group.folder.accessStatus === 'partial') return '只读'
  return '本地项目'
}

function createInFolder(id: string): void {
  ui.showPage('chat')
  chatStore.createConversation(id)
}

function handleCreateConversation(): void {
  closeMenus()
  ui.showPage('chat')
  chatStore.createConversation()
}

function startCreateFolder(): void {
  closeMenus()
  isCreatingFolder.value = true
  newFolderName.value = ''

  nextTick(() => {
    document.querySelector<HTMLInputElement>('[data-new-folder-input="true"]')?.focus()
  })
}

async function commitCreateFolder(): Promise<void> {
  if (isOpeningProject.value) return
  isOpeningProject.value = true
  try {
    const folder = await chatStore.createFolder(newFolderName.value)
    if (!folder) return
    cancelCreateFolder()
    openProject(folder.id)
  } finally {
    isOpeningProject.value = false
  }
}

async function importProject(): Promise<void> {
  if (isOpeningProject.value) return
  closeMenus()
  isOpeningProject.value = true
  try {
    const folder = await chatStore.importWorkspaceFolder()
    if (!folder) return
    cancelCreateFolder()
    openProject(folder.id)
  } finally {
    isOpeningProject.value = false
  }
}

function changeProjectDirectory(folderId: string): void {
  closeMenus()
  void chatStore.changeFolderWorkspace(folderId)
}

function cancelCreateFolder(): void {
  isCreatingFolder.value = false
  newFolderName.value = ''
}

function startNamingComposition(): void {
  isNamingComposing.value = true
}

function endNamingComposition(): void {
  isNamingComposing.value = false
}

function isComposingKey(event: KeyboardEvent): boolean {
  return isNamingComposing.value || event.isComposing || event.keyCode === 229
}

function handleNamingKeydown(event: KeyboardEvent, commit: () => void, cancel: () => void): void {
  if (isComposingKey(event)) {
    return
  }

  if (event.key === 'Enter') {
    event.preventDefault()
    commit()
    return
  }

  if (event.key === 'Escape') {
    event.preventDefault()
    cancel()
  }
}

function handleCreateFolderKeydown(event: KeyboardEvent): void {
  handleNamingKeydown(event, () => void commitCreateFolder(), cancelCreateFolder)
}

function handleRenameFolderKeydown(event: KeyboardEvent): void {
  handleNamingKeydown(event, () => void commitRenameFolder(), cancelRenameFolder)
}

function handleRenameConversationKeydown(event: KeyboardEvent): void {
  handleNamingKeydown(event, commitRenameConversation, cancelRenameConversation)
}

function handleSelectConversation(conversationId: string): void {
  closeMenus()
  ui.showPage('chat')
  chatStore.selectConversation(conversationId)
}

function openProject(folderId: string): void {
  const group = folderGroups.value.find((entry) => entry.folder.id === folderId)
  if (!group) return
  if (group.isCollapsed) toggleFolder(folderId)
  const recent = group.conversations.reduce<Conversation | undefined>(
    (latest, conversation) =>
      !latest || latest.updatedAt < conversation.updatedAt ? conversation : latest,
    undefined
  )
  const current = group.conversations.find((entry) => entry.id === activeConversationId.value)
  const target = current ?? recent
  if (target) handleSelectConversation(target.id)
  else createInFolder(folderId)
}

function handleUngroupedSelect(): void {
  if (!activeFolderId.value) return
  const conversation = ungroupedConversations.value[0]
  if (conversation) handleSelectConversation(conversation.id)
  else {
    ui.showPage('chat')
    chatStore.createConversation(null)
  }
}

const allFoldersCollapsed = computed(
  () =>
    folderGroups.value.length > 0 &&
    folderGroups.value.every((group) => collapsedFolderIds.value.has(group.folder.id))
)

function toggleAllFolders(): void {
  collapsedFolderIds.value = allFoldersCollapsed.value
    ? new Set()
    : new Set(folderGroups.value.map((group) => group.folder.id))
}

function toggleFolder(folderId: string): void {
  const nextIds = new Set(collapsedFolderIds.value)

  if (nextIds.has(folderId)) {
    nextIds.delete(folderId)
  } else {
    nextIds.add(folderId)
  }

  collapsedFolderIds.value = nextIds
}

// 双击会话标题时进入重命名状态，并自动聚焦输入框。
function startRenameConversation(conversation: Conversation): void {
  closeMenus()
  editingFolderId.value = ''
  editingConversationId.value = conversation.id
  editingTitle.value = conversation.title

  nextTick(() => {
    const input = document.querySelector<HTMLInputElement>(
      `[data-rename-input="${CSS.escape(conversation.id)}"]`
    )
    input?.focus()
    input?.select()
  })
}

// 保存当前重命名输入。
function commitRenameConversation(): void {
  if (!editingConversationId.value) {
    return
  }

  chatStore.renameConversation(editingConversationId.value, editingTitle.value)
  editingConversationId.value = ''
  editingTitle.value = ''
}

// 取消当前重命名输入。
function cancelRenameConversation(): void {
  editingConversationId.value = ''
  editingTitle.value = ''
}

function startRenameFolder(folder: ConversationFolder): void {
  closeMenus()
  editingConversationId.value = ''
  editingFolderId.value = folder.id
  editingFolderName.value = folder.name

  nextTick(() => {
    const input = document.querySelector<HTMLInputElement>(
      `[data-folder-rename-input="${CSS.escape(folder.id)}"]`
    )
    input?.focus()
    input?.select()
  })
}

async function commitRenameFolder(): Promise<void> {
  if (!editingFolderId.value) {
    return
  }

  const folderId = editingFolderId.value
  const name = editingFolderName.value

  if (!name.trim()) {
    await chatStore.renameFolder(folderId, name)
    return
  }

  await chatStore.renameFolder(folderId, name)
  editingFolderId.value = ''
  editingFolderName.value = ''
}

function cancelRenameFolder(): void {
  editingFolderId.value = ''
  editingFolderName.value = ''
}

function requestDeleteConversation(conversation: Conversation): void {
  closeMenus()
  pendingDeleteConversation.value = conversation
}

// 删除会话；如果删到没有会话，store 会自动创建一个新会话。
function confirmDeleteConversation(): void {
  const conversation = pendingDeleteConversation.value

  if (!conversation) {
    return
  }

  chatStore.deleteConversation(conversation.id)
  pendingDeleteConversation.value = null
}

function cancelDeleteConversation(): void {
  pendingDeleteConversation.value = null
}

function requestDeleteFolder(folder: ConversationFolder): void {
  closeMenus()
  pendingDeleteFolder.value = folder
}

async function confirmDeleteFolder(): Promise<void> {
  const folder = pendingDeleteFolder.value

  if (!folder) {
    return
  }

  await chatStore.deleteFolder(folder.id)
  pendingDeleteFolder.value = null
}

function cancelDeleteFolder(): void {
  pendingDeleteFolder.value = null
}

function toggleConversationMenu(conversationId: string, event: MouseEvent): void {
  openFolderMenuId.value = ''
  if (event.type !== 'contextmenu' && openConversationMenuId.value === conversationId) {
    openConversationMenuId.value = ''
    return
  }
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const x = event.type === 'contextmenu' ? event.clientX : rect.left
  const y = event.type === 'contextmenu' ? event.clientY : rect.bottom + 4
  menuPosition.value = {
    x: Math.max(6, Math.min(x, window.innerWidth - 228)),
    y: Math.max(6, Math.min(y, window.innerHeight - 320))
  }
  openConversationMenuId.value = conversationId
  void nextTick(() => conversationMenu.value?.querySelector<HTMLButtonElement>('button')?.focus())
}

function toggleConversationPreference(type: 'pinned' | 'archived', item: Conversation): void {
  const enabled = preferences.toggle(type, item.id)
  closeMenus()
  if (type === 'archived' && enabled && item.id === activeConversationId.value)
    ui.showPage('archived')
  ui.notify(
    type === 'pinned'
      ? enabled
        ? '会话已置顶'
        : '已取消置顶'
      : enabled
        ? '会话已归档'
        : '会话已恢复到侧栏'
  )
}

async function exportMarkdown(item: Conversation): Promise<void> {
  closeMenus()
  try {
    const response = await fetch(
      `http://127.0.0.1:8000/api/v1/conversations/${encodeURIComponent(item.id)}/messages`
    )
    if (!response.ok) throw new Error()
    const result: { messages: { role: string; content: string }[] } = await response.json()
    const body = [
      `# ${item.title.replace(/[\r\n]/g, ' ')}`,
      ...result.messages
        .filter((message) => ['user', 'assistant'].includes(message.role))
        .map((message) => `## ${message.role === 'user' ? '用户' : 'Uikana'}\n\n${message.content}`)
    ].join('\n\n')
    if (await window.api.fileContext.saveMarkdown(item.title, body)) ui.notify('Markdown 已导出')
  } catch {
    ui.notify('导出 Markdown 失败，请重试。', 'error')
  }
}

async function copyWorkspace(item: Conversation): Promise<void> {
  closeMenus()
  if (!item.workspacePath) return
  try {
    await navigator.clipboard.writeText(item.workspacePath)
    ui.notify('工作区路径已复制')
  } catch {
    ui.notify('无法复制工作区路径。', 'error')
  }
}

function menuKey(event: KeyboardEvent): void {
  if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
  const buttons = [
    ...(conversationMenu.value?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? [])
  ]
  if (!buttons.length) return
  event.preventDefault()
  const current = buttons.indexOf(document.activeElement as HTMLButtonElement)
  const next =
    event.key === 'Home'
      ? 0
      : event.key === 'End'
        ? buttons.length - 1
        : (current + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length
  buttons[next].focus()
}

function toggleFolderMenu(folderId: string): void {
  openConversationMenuId.value = ''
  openFolderMenuId.value = openFolderMenuId.value === folderId ? '' : folderId
}

function closeMenus(): void {
  openConversationMenuId.value = ''
  openFolderMenuId.value = ''
}

function handleMoveConversation(conversation: Conversation, folderId: string | null): void {
  closeMenus()
  void chatStore.moveConversation(conversation.id, folderId)
}

function handleDocumentPointerDown(event: PointerEvent): void {
  const target = event.target

  if (
    target instanceof Element &&
    target.closest('[data-sidebar-menu], [data-sidebar-menu-trigger]')
  ) {
    return
  }

  closeMenus()
}

function handleDocumentKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape' || isComposingKey(event)) {
    return
  }

  closeMenus()
}

function handleConversationDragStart(event: DragEvent, conversation: Conversation): void {
  if (editingConversationId.value === conversation.id) {
    event.preventDefault()
    return
  }

  event.dataTransfer?.setData('text/plain', conversation.id)

  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
  }

  draggingConversationId.value = conversation.id
}

function handleConversationDragEnd(): void {
  clearDragState()
}

function handleDropZoneDragOver(folderId: string | null, event: DragEvent): void {
  if (!draggingConversationId.value) {
    return
  }

  event.preventDefault()
  dragOverFolderId.value = folderId

  if (event.dataTransfer) {
    event.dataTransfer.dropEffect = 'move'
  }
}

function handleDropZoneLeave(folderId: string | null, event: DragEvent): void {
  if (dragOverFolderId.value !== folderId) {
    return
  }

  const nextTarget = event.relatedTarget

  if (nextTarget instanceof Node && (event.currentTarget as HTMLElement).contains(nextTarget)) {
    return
  }

  dragOverFolderId.value = undefined
}

function handleDropConversation(folderId: string | null, event: DragEvent): void {
  event.preventDefault()

  const conversationId = event.dataTransfer?.getData('text/plain') || draggingConversationId.value

  if (!conversationId) {
    clearDragState()
    return
  }

  closeMenus()
  void chatStore.moveConversation(conversationId, folderId)
  clearDragState()
}

function clearDragState(): void {
  draggingConversationId.value = ''
  dragOverFolderId.value = undefined
}
</script>

<template>
  <aside class="app-sidebar">
    <div class="project-actions">
      <button class="new-task-button" @click="handleCreateConversation">
        <Plus :size="15" /><span>新建任务</span
        ><span class="shortcut" aria-hidden="true"><kbd>⌘</kbd>+<kbd>N</kbd></span></button
      ><button
        class="project-search"
        aria-label="搜索任务"
        title="搜索任务"
        @click="ui.paletteOpen = true"
      >
        <Search :size="17" />
      </button>
    </div>
    <p v-if="chatHistoryError" class="sidebar-error" role="alert">{{ chatHistoryError }}</p>

    <section class="conversation-section">
      <div class="project-heading">
        <span>项目</span>
        <div class="project-actions-inline">
          <button
            type="button"
            :title="allFoldersCollapsed ? '展开全部项目' : '折叠全部项目'"
            :aria-label="allFoldersCollapsed ? '展开全部项目' : '折叠全部项目'"
            :disabled="!folderGroups.length"
            @click="toggleAllFolders"
          >
            <ChevronsUpDown v-if="allFoldersCollapsed" :size="15" />
            <ChevronsDownUp v-else :size="15" />
          </button>
          <button
            type="button"
            title="打开本地项目"
            aria-label="打开本地项目"
            :disabled="isOpeningProject"
            @click="importProject"
          >
            <FolderOpen :size="15" />
          </button>
          <button
            type="button"
            title="新建空白项目"
            aria-label="新建空白项目"
            :disabled="isOpeningProject"
            :aria-expanded="isCreatingFolder"
            @click="isCreatingFolder ? cancelCreateFolder() : startCreateFolder()"
          >
            <Plus :size="15" />
          </button>
        </div>
      </div>

      <form v-if="isCreatingFolder" class="folder-create" @submit.prevent="commitCreateFolder">
        <input
          v-model="newFolderName"
          data-new-folder-input="true"
          aria-label="项目名称"
          placeholder="项目名称"
          @compositionstart="startNamingComposition"
          @compositionend="endNamingComposition"
          @keydown="handleCreateFolderKeydown"
        />
        <button type="submit" :disabled="!newFolderName.trim() || isOpeningProject">创建</button>
      </form>

      <div class="sidebar-scroll">
        <article v-for="group in folderGroups" :key="group.folder.id" class="folder-block">
          <div
            class="folder-row"
            :class="{
              active: group.folder.id === activeFolderId,
              missing: group.folder.missing,
              'drop-target': draggingConversationId && dragOverFolderId === group.folder.id
            }"
            @dragover="handleDropZoneDragOver(group.folder.id, $event)"
            @dragleave="handleDropZoneLeave(group.folder.id, $event)"
            @drop="handleDropConversation(group.folder.id, $event)"
          >
            <button
              class="folder-toggle"
              type="button"
              :aria-label="group.isCollapsed ? '展开项目' : '折叠项目'"
              :aria-expanded="!group.isCollapsed"
              :title="group.isCollapsed ? '展开项目' : '折叠项目'"
              @click="toggleFolder(group.folder.id)"
            >
              <Folder v-if="group.isCollapsed" :size="15" aria-hidden="true" />
              <FolderOpen v-else :size="15" aria-hidden="true" />
            </button>

            <input
              v-if="editingFolderId === group.folder.id"
              v-model="editingFolderName"
              class="folder-title-input"
              :data-folder-rename-input="group.folder.id"
              @blur="commitRenameFolder"
              @compositionstart="startNamingComposition"
              @compositionend="endNamingComposition"
              @keydown="handleRenameFolderKeydown"
            />

            <button
              v-else
              class="folder-title-button"
              type="button"
              :title="group.folder.workspacePath || group.folder.name"
              :aria-current="group.folder.id === activeFolderId ? 'true' : undefined"
              @click="openProject(group.folder.id)"
            >
              <span class="folder-title">{{ group.folder.name }}</span>
              <small
                :class="{ missing: group.folder.missing || group.folder.accessStatus === 'denied' }"
              >
                {{ getFolderMeta(group) }}
              </small>
            </button>

            <button
              class="project-add-task"
              :title="`在 ${group.folder.name} 中新建任务`"
              :aria-label="`在 ${group.folder.name} 中新建任务`"
              @click="createInFolder(group.folder.id)"
            >
              <Plus :size="13" />
            </button>
            <button
              class="row-icon-button"
              type="button"
              data-sidebar-menu-trigger="folder"
              :data-sidebar-menu-id="group.folder.id"
              aria-haspopup="menu"
              :aria-expanded="openFolderMenuId === group.folder.id"
              aria-label="项目更多操作"
              title="项目更多操作"
              @click.stop="toggleFolderMenu(group.folder.id)"
            >
              <MoreHorizontal :size="15" />
            </button>

            <div
              v-if="openFolderMenuId === group.folder.id"
              class="row-menu folder-menu"
              data-sidebar-menu="folder"
              :data-sidebar-menu-id="group.folder.id"
              role="menu"
            >
              <button type="button" role="menuitem" @click="startRenameFolder(group.folder)">
                重命名
              </button>
              <button
                type="button"
                role="menuitem"
                :disabled="chatStore.isChangingFolderWorkspace || chatStore.isSelectingWorkspace"
                title="跟随项目目录的会话会一并切换"
                @click="changeProjectDirectory(group.folder.id)"
              >
                <FolderOpen :size="13" />
                {{ group.folder.workspacePath ? '更换项目目录' : '关联项目目录' }}
              </button>
              <button
                type="button"
                class="danger"
                role="menuitem"
                @click="requestDeleteFolder(group.folder)"
              >
                <Trash2 :size="13" />
                解散项目
              </button>
            </div>
          </div>

          <div v-if="!group.isCollapsed" class="folder-conversations">
            <div
              v-for="conversation in group.conversations"
              :key="conversation.id"
              class="conversation-item"
              :class="{
                active: conversation.id === activeConversationId,
                dragging: draggingConversationId === conversation.id
              }"
              :draggable="editingConversationId !== conversation.id"
              @contextmenu.prevent="toggleConversationMenu(conversation.id, $event)"
              @dragstart="handleConversationDragStart($event, conversation)"
              @dragend="handleConversationDragEnd"
            >
              <input
                v-if="editingConversationId === conversation.id"
                v-model="editingTitle"
                class="conversation-title-input"
                :data-rename-input="conversation.id"
                @blur="commitRenameConversation"
                @compositionstart="startNamingComposition"
                @compositionend="endNamingComposition"
                @keydown="handleRenameConversationKeydown"
              />

              <button
                v-else
                class="conversation-select"
                type="button"
                @click="handleSelectConversation(conversation.id)"
                @dblclick="startRenameConversation(conversation)"
              >
                <Pin
                  v-if="preferences.has('pinned', conversation.id)"
                  class="conversation-pin"
                  :size="12"
                  aria-label="已置顶"
                />
                <span class="conversation-title">{{ conversation.title }}</span>
                <span
                  v-if="approvalsWaiting(conversation.id)"
                  class="approval-badge"
                  :title="`等待审批 · ${approvalsWaiting(conversation.id)}`"
                  aria-label="等待审批"
                >
                  <ShieldAlert :size="12" />
                </span>
                <span
                  v-else-if="isRunning(conversation.id)"
                  class="running-dot"
                  aria-label="正在生成"
                  title="正在生成"
                />
              </button>

              <button
                class="row-icon-button"
                type="button"
                data-sidebar-menu-trigger="conversation"
                :data-sidebar-menu-id="conversation.id"
                aria-haspopup="menu"
                :aria-expanded="openConversationMenuId === conversation.id"
                aria-label="会话更多操作"
                title="会话更多操作"
                @click.stop="toggleConversationMenu(conversation.id, $event)"
              >
                <MoreHorizontal :size="15" />
              </button>

              <button
                class="delete-conversation-button"
                type="button"
                aria-label="删除会话"
                title="删除会话"
                @click.stop="requestDeleteConversation(conversation)"
              >
                <Trash2 :size="14" />
              </button>
            </div>
            <div v-if="!group.conversations.length" class="folder-empty">暂无会话</div>
          </div>
        </article>

        <section
          class="ungrouped-block"
          :class="{
            selected: activeFolderId === null,
            'drop-target': draggingConversationId && dragOverFolderId === null
          }"
          @click.self="handleUngroupedSelect"
          @dragover="handleDropZoneDragOver(null, $event)"
          @dragleave="handleDropZoneLeave(null, $event)"
          @drop="handleDropConversation(null, $event)"
        >
          <button type="button" class="section-title" @click="handleUngroupedSelect">未分组</button>

          <div
            v-for="conversation in ungroupedConversations"
            :key="conversation.id"
            class="conversation-item"
            :class="{
              active: conversation.id === activeConversationId,
              dragging: draggingConversationId === conversation.id
            }"
            :draggable="editingConversationId !== conversation.id"
            @contextmenu.prevent="toggleConversationMenu(conversation.id, $event)"
            @dragstart="handleConversationDragStart($event, conversation)"
            @dragend="handleConversationDragEnd"
          >
            <input
              v-if="editingConversationId === conversation.id"
              v-model="editingTitle"
              class="conversation-title-input"
              :data-rename-input="conversation.id"
              @blur="commitRenameConversation"
              @compositionstart="startNamingComposition"
              @compositionend="endNamingComposition"
              @keydown="handleRenameConversationKeydown"
            />

            <button
              v-else
              class="conversation-select"
              type="button"
              @click="handleSelectConversation(conversation.id)"
              @dblclick="startRenameConversation(conversation)"
            >
              <Pin
                v-if="preferences.has('pinned', conversation.id)"
                class="conversation-pin"
                :size="12"
                aria-label="已置顶"
              />
              <span class="conversation-title">{{ conversation.title }}</span>
              <span
                v-if="approvalsWaiting(conversation.id)"
                class="approval-badge"
                :title="`等待审批 · ${approvalsWaiting(conversation.id)}`"
                aria-label="等待审批"
              >
                <ShieldAlert :size="12" />
              </span>
              <span
                v-else-if="isRunning(conversation.id)"
                class="running-dot"
                aria-label="正在生成"
                title="正在生成"
              />
            </button>

            <button
              class="row-icon-button"
              type="button"
              data-sidebar-menu-trigger="conversation"
              :data-sidebar-menu-id="conversation.id"
              aria-haspopup="menu"
              :aria-expanded="openConversationMenuId === conversation.id"
              aria-label="会话更多操作"
              title="会话更多操作"
              @click.stop="toggleConversationMenu(conversation.id, $event)"
            >
              <MoreHorizontal :size="15" />
            </button>

            <button
              class="delete-conversation-button"
              type="button"
              aria-label="删除会话"
              title="删除会话"
              @click.stop="requestDeleteConversation(conversation)"
            >
              <Trash2 :size="14" />
            </button>
          </div>
        </section>
      </div>
    </section>

    <section v-if="pendingDeleteConversation" class="sidebar-confirm" role="dialog">
      <h2>删除会话？</h2>
      <p>该操作会永久删除此会话及其消息记录，无法撤销。</p>
      <div>
        <button type="button" @click="cancelDeleteConversation">取消</button>
        <button type="button" class="danger" @click="confirmDeleteConversation">确认删除</button>
      </div>
    </section>

    <section v-if="pendingDeleteFolder" class="folder-delete-confirm" role="dialog">
      <h2>解散文件夹？</h2>
      <p>只会解散文件夹，会话将移回未分组，不会删除会话。</p>
      <div>
        <button type="button" @click="cancelDeleteFolder">取消</button>
        <button type="button" class="danger" @click="confirmDeleteFolder">确认解散</button>
      </div>
    </section>

    <Teleport to="body">
      <div
        v-if="menuConversation"
        ref="conversationMenu"
        class="row-menu conversation-menu"
        :style="{ left: menuPosition.x + 'px', top: menuPosition.y + 'px' }"
        data-sidebar-menu="conversation"
        role="menu"
        aria-label="会话操作"
        @keydown="menuKey"
      >
        <button role="menuitem" @click="startRenameConversation(menuConversation)">重命名</button>
        <button role="menuitem" @click="toggleConversationPreference('pinned', menuConversation)">
          {{ preferences.has('pinned', menuConversation.id) ? '取消置顶' : '置顶' }}
        </button>
        <button role="menuitem" @click="toggleConversationPreference('archived', menuConversation)">
          归档
        </button>
        <button role="menuitem" @click="exportMarkdown(menuConversation)">导出 Markdown</button>
        <button
          role="menuitem"
          :disabled="!menuConversation.workspacePath"
          @click="copyWorkspace(menuConversation)"
        >
          复制工作区路径
        </button>
        <button
          role="menuitem"
          :disabled="menuConversation.folderId === null"
          @click="handleMoveConversation(menuConversation, null)"
        >
          移回未分组
        </button>
        <button
          v-for="folder in folders"
          :key="folder.id"
          role="menuitem"
          :disabled="menuConversation.folderId === folder.id"
          @click="handleMoveConversation(menuConversation, folder.id)"
        >
          移动到 {{ folder.name }}
        </button>
        <button class="danger" role="menuitem" @click="requestDeleteConversation(menuConversation)">
          <Trash2 :size="13" />删除会话
        </button>
      </div>
    </Teleport>
    <footer class="project-footer">
      <button @click="ui.showPage('archived')">
        <Archive :size="15" />已归档<small v-if="archivedCount">{{ archivedCount }}</small>
      </button>
      <span
        class="connection-status"
        :class="{ online: services.canUseAi }"
        :title="services.canUseAi ? '本地服务已连接' : 'AI 服务连接中断'"
      >
        <i />{{ services.canUseAi ? '已连接' : 'AI 未就绪' }}
      </span>
    </footer>
  </aside>
</template>

<style scoped>
.row-menu.conversation-menu {
  position: fixed;
  z-index: 360;
  width: 216px;
  max-height: min(310px, calc(100vh - 12px));
  overflow: auto;
  box-shadow: var(--ui-shadow);
}
.conversation-pin,
.approval-badge,
.running-dot {
  flex: 0 0 auto;
}
.conversation-pin {
  color: var(--ui-muted);
}
.approval-badge {
  color: var(--ui-warning);
  display: inline-flex;
}
.running-dot,
.connection-status i {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--ui-info);
}
@media (prefers-reduced-motion: no-preference) {
  .running-dot {
    animation: generating-opacity 1.6s ease-in-out infinite alternate;
  }
}
@keyframes generating-opacity {
  to {
    opacity: 0.45;
  }
}
.connection-status {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--ui-muted);
  font-size: 11px;
  white-space: nowrap;
}
.connection-status i {
  background: var(--ui-warning);
}
.connection-status.online i {
  background: var(--ui-success);
}
.app-sidebar {
  box-sizing: border-box;
  display: flex;
  height: 100%;
  min-width: 0;
  flex-direction: column;
  gap: clamp(10px, 1.8vh, 16px);
  border-right: 1px solid rgba(var(--ui-accent-rgb), 0.18);
  background:
    linear-gradient(180deg, rgba(var(--ui-accent-rgb), 0.08), transparent 220px), var(--ui-bg);
  overflow: hidden;
  padding: clamp(12px, 1.8vw, 20px);
}

.sidebar-error {
  margin: 0;
  border: 1px solid rgba(var(--ui-danger-rgb), 0.24);
  border-radius: 8px;
  background: rgba(var(--ui-danger-rgb), 0.08);
  color: var(--ui-danger);
  font-size: 12px;
  line-height: 1.45;
  padding: 8px 10px;
}

.conversation-section {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 8px;
  overflow: hidden;
}

.sidebar-scroll {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  padding-right: 2px;
}

.section-title {
  flex: 0 0 auto;
  overflow: hidden;
  color: var(--ui-subtle);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0;
  text-overflow: ellipsis;
  text-transform: uppercase;
  white-space: nowrap;
  padding: 3px 5px;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}

.folder-create input,
.folder-title-input,
.conversation-title-input {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 30px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.44);
  border-radius: 7px;
  background: rgba(var(--ui-text-rgb), 0.72);
  color: var(--ui-text);
  outline: none;
  padding: 0 8px;
}

.folder-block,
.ungrouped-block {
  display: grid;
  gap: 4px;
  min-width: 0;
}

.ungrouped-block {
  border: 1px solid transparent;
  border-radius: 8px;
  padding: 2px;
}

.folder-row,
.conversation-item {
  position: relative;
  flex: 0 0 auto;
  display: grid;
  min-height: 38px;
  min-width: 0;
  width: 100%;
  align-items: center;
  border: 1px solid transparent;
  border-radius: 8px;
  background: transparent;
  color: var(--ui-muted);
}

.folder-row {
  grid-template-columns: 48px minmax(0, 1fr) 30px;
  padding: 0 4px 0 0;
}

.conversation-item {
  grid-template-columns: minmax(0, 1fr) 30px 30px;
  padding: 0 4px 0 10px;
}

.folder-conversations {
  display: grid;
  gap: 4px;
  padding-left: 14px;
}

.folder-row:hover,
.conversation-item:hover {
  background: rgba(var(--ui-text-rgb), 0.045);
  color: var(--ui-text);
}

.folder-row.active,
.conversation-item.active {
  border-color: rgba(var(--ui-accent-rgb), 0.35);
  background: rgba(var(--ui-accent-rgb), 0.14);
  color: var(--ui-text);
}

.folder-row.selected,
.ungrouped-block.selected {
  border-color: rgba(var(--ui-accent-rgb), 0.26);
  background: rgba(var(--ui-accent-rgb), 0.08);
}

.folder-row.missing {
  border-color: rgba(var(--ui-danger-rgb), 0.3);
  background: rgba(var(--ui-danger-rgb), 0.06);
}

.folder-row.drop-target,
.ungrouped-block.drop-target {
  border-color: rgba(var(--ui-accent-rgb), 0.62);
  background: rgba(var(--ui-accent-rgb), 0.16);
}

.conversation-item.dragging {
  opacity: 0.44;
}

.folder-toggle,
.folder-title-button,
.conversation-select,
.row-icon-button,
.delete-conversation-button {
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
}

.folder-toggle {
  display: grid;
  min-width: 0;
  height: 36px;
  place-items: center;
  padding: 0;
}

.folder-title-button,
.conversation-select {
  display: flex;
  min-width: 0;
  width: 100%;
  height: 36px;
  align-items: center;
  gap: 8px;
  padding: 0;
  text-align: left;
}

.folder-title,
.conversation-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.folder-title-button small {
  flex: 0 0 auto;
  color: var(--ui-subtle);
  font-size: 10px;
}

.folder-title-button small.missing {
  color: var(--ui-danger);
}

.row-icon-button,
.delete-conversation-button {
  display: grid;
  width: 30px;
  height: 30px;
  place-items: center;
  border-radius: 7px;
  color: var(--ui-subtle);
  opacity: 0;
  transition:
    background 160ms ease,
    color 160ms ease,
    opacity 160ms ease;
}

.folder-row:hover .row-icon-button,
.folder-row.active .row-icon-button,
.conversation-item:hover .row-icon-button,
.conversation-item.active .row-icon-button,
.conversation-item:hover .delete-conversation-button,
.conversation-item.active .delete-conversation-button {
  opacity: 1;
}

.row-icon-button:hover {
  background: rgba(var(--ui-accent-rgb), 0.12);
  color: var(--ui-text);
}

.delete-conversation-button:hover {
  background: rgba(var(--ui-danger-rgb), 0.12);
  color: var(--ui-danger);
}

.row-menu {
  position: absolute;
  top: 32px;
  right: 4px;
  z-index: 30;
  display: grid;
  min-width: min(210px, 72vw);
  gap: 2px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 8px;
  background: var(--ui-bg);
  box-shadow: 0 16px 38px rgba(0, 0, 0, 0.34);
  padding: 5px;
}

.row-menu button {
  display: flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  font-size: 12px;
  overflow: hidden;
  padding: 8px 9px;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.row-menu button:hover:not(:disabled) {
  background: rgba(var(--ui-accent-rgb), 0.13);
  color: var(--ui-text);
}

.row-menu button:disabled {
  cursor: default;
  opacity: 0.42;
}

.row-menu button.danger {
  color: var(--ui-danger);
}

.sidebar-confirm,
.folder-delete-confirm {
  border: 1px solid rgba(var(--ui-danger-rgb), 0.32);
  border-radius: 10px;
  background: rgba(var(--ui-danger-rgb), 0.08);
  color: var(--ui-text);
  padding: 12px;
}

.sidebar-confirm h2,
.folder-delete-confirm h2 {
  margin: 0;
  font-size: 14px;
}

.sidebar-confirm p,
.folder-delete-confirm p {
  margin: 8px 0 0;
  color: var(--ui-text);
  font-size: 12px;
  line-height: 1.5;
}

.sidebar-confirm div,
.folder-delete-confirm div {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 12px;
}

.sidebar-confirm button,
.folder-delete-confirm button {
  min-height: 32px;
  border: 1px solid rgba(var(--ui-accent-rgb), 0.2);
  border-radius: 7px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 12px;
  padding: 0 10px;
}

.sidebar-confirm button.danger,
.folder-delete-confirm button.danger {
  border-color: rgba(var(--ui-danger-rgb), 0.52);
  background: rgba(var(--ui-danger-rgb), 0.14);
  color: var(--ui-danger);
}

/* 紧凑模式由应用壳以完整抽屉呈现，侧栏内的输入和确认始终保留。 */
.app-sidebar {
  background: var(--ui-sidebar);
  border: 0;
  padding: 16px 12px 10px;
  gap: 12px;
}
.folder-row {
  border: 0;
}
.folder-row.active,
.conversation-item.active {
  background: var(--ui-accent-soft);
}
.conversation-item {
  border-color: transparent;
  border-radius: 7px;
}
.conversation-select {
  padding-block: 6px;
}

.app-sidebar {
  padding: calc(var(--window-titlebar-inset, 0px) + 12px) 10px 10px;
  gap: 18px;
  background: var(--ui-sidebar);
}
.project-actions {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 36px;
  gap: 7px;
}
.new-task-button,
.project-search {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 9px;
  min-width: 0;
  height: 37px;
  background: var(--ui-elevated);
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  font-size: 12px;
}
.new-task-button kbd {
  margin-left: auto;
  color: var(--ui-subtle);
  font-size: 10px;
}
.new-task-button {
  padding: 0 10px;
  justify-content: flex-start;
}
.project-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--ui-muted);
  font-size: 11px;
  padding: 0 5px 8px;
}
.project-heading button,
.project-add-task {
  display: grid;
  place-items: center;
  border: 0;
  background: transparent;
  color: var(--ui-muted);
  padding: 3px;
  border-radius: 5px;
  cursor: pointer;
}
.project-actions-inline {
  display: flex;
  gap: 3px;
}
.project-heading button:hover:enabled,
.project-add-task:hover:enabled {
  color: var(--ui-text);
  background: var(--ui-hover);
}
.project-heading button:disabled {
  opacity: 0.4;
  cursor: default;
}
.folder-create {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 5px;
  padding: 0 4px;
}
.folder-create input {
  background: var(--ui-surface);
  border-color: var(--ui-border);
}
.folder-create input:focus {
  border-color: var(--ui-accent);
}
.folder-create button {
  padding: 0 7px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  color: var(--ui-text);
  background: var(--ui-hover);
  font-size: 11px;
  cursor: pointer;
}
.folder-create button:disabled {
  color: var(--ui-subtle);
  cursor: default;
}
.folder-row {
  grid-template-columns: 20px minmax(0, 1fr) 20px 20px;
  gap: 3px;
  min-height: 34px;
  padding: 0 3px;
}
.folder-row.active {
  background: var(--ui-hover);
  border-color: var(--ui-border);
}
.folder-title-button {
  gap: 6px;
}
.folder-title-button small {
  border-radius: 4px;
  padding: 1px 4px;
  background: var(--ui-hover);
  font-size: 9px;
}
.folder-title {
  font-size: 12px;
  font-weight: 500;
}
.folder-conversations {
  padding-left: 16px;
}
.conversation-item {
  min-height: 31px;
  padding: 0 5px;
  grid-template-columns: minmax(0, 1fr) 24px 22px;
}
.conversation-title {
  font-size: 11px;
}
.row-icon-button,
.delete-conversation-button {
  opacity: 0;
  width: 22px;
  height: 26px;
}
.folder-row:hover .row-icon-button,
.conversation-item:hover button,
.row-icon-button:focus-visible,
.delete-conversation-button:focus-visible {
  opacity: 1;
}
.folder-empty {
  padding: 3px 7px;
  color: var(--ui-subtle);
  font-size: 11px;
}
.project-footer {
  margin-top: auto;
}
.project-footer button {
  display: flex;
  align-items: center;
  gap: 9px;
  border: 0;
  background: transparent;
  color: var(--ui-muted);
  font-size: 12px;
  padding: 8px;
}
/* 参考应用 对齐：无填充项目行、40px 新建任务按钮、弱化分区标题。 */
.app-sidebar {
  gap: 12px;
}
.project-actions {
  grid-template-columns: minmax(0, 1fr) 40px;
  gap: 8px;
}
.new-task-button,
.project-search {
  height: 40px;
  border: 0.5px solid rgba(var(--ui-text-rgb), 0.08);
  background: rgba(var(--ui-text-rgb), 0.04);
  font-size: 14px;
  font-weight: 500;
}
.new-task-button {
  gap: 10px;
  padding: 0 12px;
}
.new-task-button .shortcut {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  margin-left: auto;
  color: rgba(var(--ui-text-rgb), 0.35);
  font-size: 10px;
}
.new-task-button kbd {
  display: inline-grid;
  min-width: 18px;
  height: 18px;
  place-items: center;
  margin: 0;
  border: 0.5px solid rgba(var(--ui-text-rgb), 0.1);
  border-radius: 4px;
  color: rgba(var(--ui-text-rgb), 0.5);
  font: inherit;
}
.project-heading {
  padding: 8px 6px 4px;
  font-size: 13px;
}
.folder-block,
.ungrouped-block {
  gap: 0;
}
.folder-row,
.folder-row.active,
.folder-row.selected,
.folder-row.missing {
  min-height: 32px;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--ui-text);
}
.folder-row {
  padding: 0 4px 0 6px;
}
.folder-row:hover {
  background: rgba(var(--ui-text-rgb), 0.04);
}
.folder-row.drop-target {
  background: rgba(var(--ui-accent-rgb), 0.16);
}
.folder-title-button,
.folder-toggle {
  height: 32px;
}
.folder-title {
  font-size: 14px;
  font-weight: 400;
}
.folder-title-button small {
  color: rgba(var(--ui-text-rgb), 0.55);
  background: rgba(var(--ui-text-rgb), 0.06);
  font-size: 10px;
}
.folder-conversations {
  gap: 0;
  padding-left: 22px;
}
.conversation-item {
  min-height: 30px;
  border: 0;
  border-radius: 4px;
  color: rgba(var(--ui-text-rgb), 0.6);
}
.conversation-item.active {
  border: 0;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-text);
}
.conversation-title {
  font-size: 13px;
}
.folder-empty {
  padding: 2px 4px 6px;
  color: var(--ui-muted);
  opacity: 0.75;
  font-size: 12px;
  line-height: 18px;
}
.project-footer button {
  font-size: 13px;
}
.project-footer button small {
  color: var(--ui-subtle);
  font-size: 12px;
}
</style>
