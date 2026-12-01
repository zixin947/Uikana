<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ChevronRight,
  Folder,
  FolderOpen,
  MoreHorizontal,
  Plus,
  Trash2,
  Search,
  Archive
} from '@lucide/vue'
import { storeToRefs } from 'pinia'
import type { Conversation, ConversationFolder } from '../stores/chat'
import { useChatStore } from '../stores/chat'
import { useInterfaceStore } from '../stores/interface'

interface FolderGroup {
  folder: ConversationFolder
  conversations: Conversation[]
  activeTime: number
  isCollapsed: boolean
}

const collapsedFolderStorageKey = 'uikana.sidebar.collapsedFolderIds'

const chatStore = useChatStore()
const ui = useInterfaceStore()

const {
  activeConversationId,
  chatHistoryError,
  conversations,
  folders,
  pendingDeleteConversationWithJobs
} = storeToRefs(chatStore)

const editingConversationId = ref('')
const editingTitle = ref('')
const editingFolderId = ref('')
const editingFolderName = ref('')
const isCreatingFolder = ref(false)
const newFolderName = ref('')
const openConversationMenuId = ref('')
const openFolderMenuId = ref('')
const isNamingComposing = ref(false)
const selectedFolderId = ref<string | null>(null)
const draggingConversationId = ref('')
const dragOverFolderId = ref<string | null | undefined>(undefined)
const pendingDeleteConversation = ref<Conversation | null>(null)
const pendingDeleteFolder = ref<ConversationFolder | null>(null)
const collapsedFolderIds = ref<Set<string>>(readCollapsedFolderIds())

const activeFolderId = computed(() => {
  return conversations.value.find((conversation) => conversation.id === activeConversationId.value)
    ?.folderId
})

const folderGroups = computed<FolderGroup[]>(() => {
  return folders.value
    .map((folder) => {
      const folderConversations = sortConversations(
        conversations.value.filter((conversation) => conversation.folderId === folder.id)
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
  return sortConversations(conversations.value.filter((conversation) => !conversation.folderId))
})

watch(
  activeFolderId,
  (folderId) => {
    selectedFolderId.value = folderId ?? null

    if (!folderId || !collapsedFolderIds.value.has(folderId)) {
      return
    }

    const nextIds = new Set(collapsedFolderIds.value)
    nextIds.delete(folderId)
    collapsedFolderIds.value = nextIds
  },
  { immediate: true }
)

watch(
  collapsedFolderIds,
  (ids) => {
    window.localStorage.setItem(collapsedFolderStorageKey, JSON.stringify([...ids]))
  },
  { deep: true }
)

watch(
  folders,
  (currentFolders) => {
    if (
      selectedFolderId.value &&
      !currentFolders.some((folder) => folder.id === selectedFolderId.value)
    ) {
      selectedFolderId.value = null
    }
  },
  { immediate: true }
)

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  document.addEventListener('keydown', handleDocumentKeydown)
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  document.removeEventListener('keydown', handleDocumentKeydown)
})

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
  if (group.folder.kind !== 'workspace') {
    return String(group.conversations.length)
  }

  return group.folder.missing ? '目录缺失' : '本地项目'
}

function createInFolder(id: string): void {
  ui.showPage('chat')
  chatStore.createConversation(id)
}

function handleCreateConversation(): void {
  closeMenus()
  ui.showPage('chat')
  chatStore.createConversation(selectedFolderId.value)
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
  const name = newFolderName.value.trim()

  if (!name) {
    await chatStore.createFolder(name)
    return
  }

  await chatStore.createFolder(name)
  isCreatingFolder.value = false
  newFolderName.value = ''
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
  const conversation = conversations.value.find((item) => item.id === conversationId)

  selectedFolderId.value = conversation?.folderId ?? null
  closeMenus()
  ui.showPage('chat')
  chatStore.selectConversation(conversationId)
}

function handleFolderHeaderClick(folderId: string): void {
  selectedFolderId.value = folderId
  toggleFolder(folderId)
}

function handleUngroupedSelect(): void {
  selectedFolderId.value = null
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

function confirmTerminateJobsAndDeleteConversation(): void {
  void chatStore.confirmDeleteConversationWithJobs()
}

function cancelTerminateJobsAndDeleteConversation(): void {
  chatStore.cancelDeleteConversationWithJobs()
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

function toggleConversationMenu(conversationId: string): void {
  openFolderMenuId.value = ''
  openConversationMenuId.value =
    openConversationMenuId.value === conversationId ? '' : conversationId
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
  selectedFolderId.value = folderId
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
  selectedFolderId.value = folderId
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
        <Plus :size="15" /><span>新建任务</span><kbd>⌘ N</kbd></button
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
        <span>项目</span
        ><button title="新建文件夹" aria-label="新建文件夹" @click="startCreateFolder">
          <Plus :size="15" />
        </button>
      </div>

      <div v-if="isCreatingFolder" class="folder-create">
        <input
          v-model="newFolderName"
          data-new-folder-input="true"
          placeholder="文件夹名称"
          @compositionstart="startNamingComposition"
          @compositionend="endNamingComposition"
          @keydown="handleCreateFolderKeydown"
        />
      </div>

      <div class="sidebar-scroll">
        <article v-for="group in folderGroups" :key="group.folder.id" class="folder-block">
          <div
            class="folder-row"
            :class="{
              active: group.folder.id === activeFolderId,
              selected: group.folder.id === selectedFolderId,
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
              :aria-label="group.isCollapsed ? '展开文件夹' : '折叠文件夹'"
              :title="group.isCollapsed ? '展开文件夹' : '折叠文件夹'"
              @click="handleFolderHeaderClick(group.folder.id)"
            >
              <ChevronRight :class="{ open: !group.isCollapsed }" :size="15" />
              <Folder v-if="group.isCollapsed" :size="15" />
              <FolderOpen v-else :size="15" />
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
              @dblclick="startRenameFolder(group.folder)"
              @click="handleFolderHeaderClick(group.folder.id)"
            >
              <span class="folder-title">{{ group.folder.name }}</span>
              <small :class="{ missing: group.folder.missing }">{{ getFolderMeta(group) }}</small>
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
              aria-label="文件夹更多操作"
              title="文件夹更多操作"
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
                class="danger"
                role="menuitem"
                @click="requestDeleteFolder(group.folder)"
              >
                <Trash2 :size="13" />
                解散文件夹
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
                <span class="conversation-title">{{ conversation.title }}</span>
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
                @click.stop="toggleConversationMenu(conversation.id)"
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

              <div
                v-if="openConversationMenuId === conversation.id"
                class="row-menu"
                data-sidebar-menu="conversation"
                :data-sidebar-menu-id="conversation.id"
                role="menu"
              >
                <button
                  type="button"
                  role="menuitem"
                  @click="startRenameConversation(conversation)"
                >
                  重命名
                </button>
                <button
                  type="button"
                  role="menuitem"
                  :disabled="conversation.folderId === null"
                  @click="handleMoveConversation(conversation, null)"
                >
                  移回未分组
                </button>
                <button
                  v-for="folder in folders"
                  :key="`${conversation.id}-${folder.id}`"
                  type="button"
                  role="menuitem"
                  :disabled="conversation.folderId === folder.id"
                  @click="handleMoveConversation(conversation, folder.id)"
                >
                  移动到 {{ folder.name }}
                </button>
                <button
                  type="button"
                  class="danger"
                  role="menuitem"
                  @click="requestDeleteConversation(conversation)"
                >
                  <Trash2 :size="13" />
                  删除会话
                </button>
              </div>
            </div>
          </div>
        </article>

        <section
          class="ungrouped-block"
          :class="{
            selected: selectedFolderId === null,
            'drop-target': draggingConversationId && dragOverFolderId === null
          }"
          @click.self="handleUngroupedSelect"
          @dragover="handleDropZoneDragOver(null, $event)"
          @dragleave="handleDropZoneLeave(null, $event)"
          @drop="handleDropConversation(null, $event)"
        >
          <div class="section-title" @click="handleUngroupedSelect">未分组</div>

          <div
            v-for="conversation in ungroupedConversations"
            :key="conversation.id"
            class="conversation-item"
            :class="{
              active: conversation.id === activeConversationId,
              dragging: draggingConversationId === conversation.id
            }"
            :draggable="editingConversationId !== conversation.id"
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
              <span class="conversation-title">{{ conversation.title }}</span>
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
              @click.stop="toggleConversationMenu(conversation.id)"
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

            <div
              v-if="openConversationMenuId === conversation.id"
              class="row-menu"
              data-sidebar-menu="conversation"
              :data-sidebar-menu-id="conversation.id"
              role="menu"
            >
              <button type="button" role="menuitem" @click="startRenameConversation(conversation)">
                重命名
              </button>
              <button
                type="button"
                role="menuitem"
                :disabled="conversation.folderId === null"
                @click="handleMoveConversation(conversation, null)"
              >
                移回未分组
              </button>
              <button
                v-for="folder in folders"
                :key="`${conversation.id}-${folder.id}`"
                type="button"
                role="menuitem"
                :disabled="conversation.folderId === folder.id"
                @click="handleMoveConversation(conversation, folder.id)"
              >
                移动到 {{ folder.name }}
              </button>
              <button
                type="button"
                class="danger"
                role="menuitem"
                @click="requestDeleteConversation(conversation)"
              >
                <Trash2 :size="13" />
                删除会话
              </button>
            </div>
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

    <section v-if="pendingDeleteConversationWithJobs" class="sidebar-confirm" role="dialog">
      <h2>终止任务并删除会话？</h2>
      <p>此会话仍有运行中的后台任务。确认后会先终止任务，再删除此会话及其消息记录。</p>
      <div>
        <button type="button" @click="cancelTerminateJobsAndDeleteConversation">取消</button>
        <button type="button" class="danger" @click="confirmTerminateJobsAndDeleteConversation">
          终止并删除
        </button>
      </div>
    </section>
    <footer class="project-footer">
      <button @click="ui.showPage('archived')"><Archive :size="15" />已归档</button>
    </footer>
  </aside>
</template>

<style scoped>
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
  display: inline-grid;
  height: 36px;
  grid-template-columns: 16px 16px;
  align-items: center;
  justify-content: center;
  padding: 0;
}

.folder-toggle .open {
  transform: rotate(90deg);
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
  padding: 18px 10px 10px;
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
}
.folder-row {
  grid-template-columns: 20px minmax(0, 1fr) 20px 20px;
  gap: 3px;
  min-height: 34px;
  padding: 0 3px;
  background: transparent !important;
}
.folder-toggle {
  width: 20px;
  min-width: 0;
}
.folder-toggle > svg:first-child {
  display: none;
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
</style>
