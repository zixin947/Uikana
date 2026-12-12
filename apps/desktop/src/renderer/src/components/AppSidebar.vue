<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  Archive,
  ArrowLeft,
  Brain,
  Check,
  ChevronDown,
  ChevronsDownUp,
  ChevronsUpDown,
  Copy,
  FileDown,
  Folder,
  FolderInput,
  FolderOpen,
  Inbox,
  MessagesSquare,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  Plus,
  Search,
  Star,
  Trash2,
  X
} from '@lucide/vue'
import { storeToRefs } from 'pinia'
import type { Conversation, ConversationFolder } from '../stores/chat'
import { useChatStore } from '../stores/chat'
import { useInterfaceStore } from '../stores/interface'
import { useComposerDraftsStore } from '../stores/composerDrafts'
import { conversationReferenceType } from '../lib/workspaceDrag'
import { useConversationPreferencesStore } from '../stores/conversationPreferences'
import { useDesktopFeaturesStore } from '../stores/desktopFeatures'
import { useServicesStore } from '../stores/services'
import { sessionMark, type SessionMark } from '../lib/sessionMark'
import ProjectMemoryDialog from './projects/ProjectMemoryDialog.vue'

type FavoriteSort = 'collected' | 'updated' | 'project'
type MemoryProject = Pick<ConversationFolder, 'id' | 'name'>

interface FavoriteEntry {
  conversation: Conversation
  folder: ConversationFolder | null
  archived: boolean
  starredAt: number
  // 按项目排序时，项目切换处显示项目名。
  projectHeading: string | null
}

// 未分组与项目共用同一套分组逻辑，key 为项目 id 或 UNGROUPED_KEY。
interface SessionGroup {
  key: string
  folder: ConversationFolder | null
  conversations: Conversation[]
  visible: Conversation[]
  hiddenCount: number
  extra: number
  activeTime: number
  isCollapsed: boolean
}

const UNGROUPED_KEY = '__ungrouped'
// 默认只展示最近 3 天内活跃的前 5 个会话，每次展开再多 10 个。
const DEFAULT_VISIBLE = 5
const EXPAND_STEP = 10
const RECENT_WINDOW_MS = 3 * 24 * 60 * 60 * 1000
const REQUIRED_SCAN_LIMIT = 50

const collapsedFolderStorageKey = 'uikana.sidebar.collapsedFolderIds'

const chatStore = useChatStore()
const ui = useInterfaceStore()
const preferences = useConversationPreferencesStore()
const services = useServicesStore()
const desktop = useDesktopFeaturesStore()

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
const memoryProject = ref<MemoryProject | null>(null)
const isNamingComposing = ref(false)
const draggingConversationId = ref('')
const dragOverFolderId = ref<string | null | undefined>(undefined)
const pendingDeleteConversation = ref<Conversation | null>(null)
const pendingDeleteFolder = ref<ConversationFolder | null>(null)
const collapsedFolderIds = ref<Set<string>>(readCollapsedFolderIds())
const extraCounts = ref<Record<string, number>>({})
const now = ref(Date.now())
const conversationMenu = ref<HTMLElement | null>(null)
const menuPosition = ref({ x: 0, y: 0 })
const menuConversation = computed(() =>
  conversations.value.find((item) => item.id === openConversationMenuId.value)
)
const visibleConversations = computed(() =>
  conversations.value.filter(
    (item) =>
      !item.parentId &&
      (item.mode ?? 'agent') === ui.appMode &&
      !preferences.isConversationArchived(item)
  )
)
const activeFolders = computed(() =>
  folders.value.filter((folder) => !preferences.has('archivedProjects', folder.id))
)
const archivedCount = computed(
  () =>
    conversations.value.filter((item) => preferences.has('archived', item.id)).length +
    folders.value.length -
    activeFolders.value.length
)

// 收藏页：支持搜索、按收藏时间 / 最新活跃 / 项目排序，以及已归档收藏。
const FAVORITE_SORT_LABELS: Record<FavoriteSort, string> = {
  collected: '收藏时间',
  updated: '最新活跃',
  project: '项目'
}
const FAVORITE_SORT_OPTIONS: [FavoriteSort, string][] = [
  ['collected', '按收藏时间'],
  ['updated', '按最新活跃'],
  ['project', '按项目']
]
const favoriteQuery = ref('')
const favoriteSort = ref<FavoriteSort>('collected')
const favoriteFilter = ref<'active' | 'archived'>('active')
const favoriteSortOpen = ref(false)

function folderName(folder: ConversationFolder | null): string {
  return folder?.name ?? '未分组'
}

const allFavorites = computed(() =>
  conversations.value
    .filter((conversation) => preferences.isStarred(conversation.id))
    .map((conversation) => ({
      conversation,
      folder: folders.value.find((folder) => folder.id === conversation.folderId) ?? null,
      archived: preferences.isConversationArchived(conversation),
      starredAt: preferences.starredAt(conversation.id) ?? conversation.updatedAt,
      projectHeading: null as string | null
    }))
)
const archivedFavoriteCount = computed(
  () => allFavorites.value.filter((entry) => entry.archived).length
)

function compareFavorites(first: FavoriteEntry, second: FavoriteEntry): number {
  if (favoriteSort.value === 'project') {
    const byProject = folderName(first.folder).localeCompare(
      folderName(second.folder),
      'zh-Hans-CN'
    )
    if (byProject) return byProject
  }
  const byTime =
    favoriteSort.value === 'updated'
      ? second.conversation.updatedAt - first.conversation.updatedAt
      : second.starredAt - first.starredAt
  if (byTime) return byTime
  return (
    first.conversation.title.localeCompare(second.conversation.title, 'zh-Hans-CN') ||
    first.conversation.id.localeCompare(second.conversation.id)
  )
}

function withProjectHeadings(entries: FavoriteEntry[]): FavoriteEntry[] {
  if (favoriteSort.value !== 'project') return entries
  let previous: string | null = null
  return entries.map((entry) => {
    const key = entry.folder?.id ?? UNGROUPED_KEY
    const heading = key === previous ? null : folderName(entry.folder)
    previous = key
    return { ...entry, projectHeading: heading }
  })
}

const favoriteSections = computed(() => {
  const query = favoriteQuery.value.trim().toLocaleLowerCase()
  const entries = allFavorites.value
    .filter((entry) => (favoriteFilter.value === 'archived' ? entry.archived : !entry.archived))
    .filter(
      (entry) =>
        !query ||
        entry.conversation.title.toLocaleLowerCase().includes(query) ||
        folderName(entry.folder).toLocaleLowerCase().includes(query)
    )
    .sort(compareFavorites)
  if (favoriteFilter.value === 'archived')
    return entries.length
      ? [{ key: 'archived', heading: null, entries: withProjectHeadings(entries) }]
      : []
  const pinned = entries.filter((entry) => preferences.has('pinned', entry.conversation.id))
  const regular = entries.filter((entry) => !preferences.has('pinned', entry.conversation.id))
  return [
    { key: 'pinned', heading: pinned.length ? '置顶' : null, entries: withProjectHeadings(pinned) },
    {
      key: 'regular',
      heading: pinned.length && regular.length ? '收藏会话' : null,
      entries: withProjectHeadings(regular)
    }
  ].filter((section) => section.entries.length)
})

const favoriteEmptyText = computed(() =>
  favoriteQuery.value.trim()
    ? '没有匹配的收藏'
    : favoriteFilter.value === 'archived'
      ? '还没有已归档的收藏'
      : '还没有收藏会话'
)

function favoriteContext(entry: FavoriteEntry): string | null {
  if (favoriteSort.value === 'project') return null
  return `${folderName(entry.folder)}${entry.archived ? ' · 已归档' : ''}`
}

function setFavoriteFilter(filter: 'active' | 'archived'): void {
  favoriteQuery.value = ''
  favoriteFilter.value = filter
}

function chooseFavoriteSort(sort: FavoriteSort): void {
  favoriteSort.value = sort
  favoriteSortOpen.value = false
}

function openFavorite(conversationId: string): void {
  closeMenus()
  chatStore.selectConversation(conversationId)
}

function handleFavoriteKeydown(event: KeyboardEvent, conversationId: string): void {
  if (event.target !== event.currentTarget || event.isComposing) return
  if (event.key !== 'Enter' && event.key !== ' ') return
  event.preventDefault()
  if (!event.repeat) openFavorite(conversationId)
}

function toggleStar(item: Conversation): void {
  const starred = preferences.toggleStar(item.id)
  closeMenus()
  ui.notify(starred ? '已收藏会话' : '已取消收藏')
}
const activity = ref<Record<string, { running: boolean; approvals: number }>>({})
const endedActivity = new Set<string>()
// 每个分组已展示的行数只增不减，避免会话状态变化时列表在眼前收缩；折叠或改变展开量时重置。
const watermarks = new Map<string, { key: string; value: number }>()
// 记住每个分组最近打开的会话，点击项目时回到它。
const lastOpenedInGroup = new Map<string, string>()
const revealed = new Map<string, string>()
let activityTimer: ReturnType<typeof setInterval> | undefined
let clockTimer: ReturnType<typeof setInterval> | undefined
let activityRead: AbortController | undefined

const currentGroupKey = computed(() =>
  chatStore.visibleConversationId ? (chatStore.activeConversation?.folderId ?? UNGROUPED_KEY) : null
)

const grouped = computed(() => {
  const members = new Map<string, Conversation[]>()
  for (const conversation of visibleConversations.value) {
    const key = conversation.folderId ?? UNGROUPED_KEY
    const list = members.get(key)
    if (list) list.push(conversation)
    else members.set(key, [conversation])
  }
  return members
})
const folderGroups = computed<SessionGroup[]>(() => {
  return activeFolders.value
    .map((folder) => {
      const folderConversations = sortConversations(grouped.value.get(folder.id) ?? [])
      const childActiveTime = Math.max(
        0,
        ...folderConversations.map((conversation) => conversation.updatedAt)
      )
      return buildGroup(
        folder.id,
        folder,
        folderConversations,
        Math.max(folder.updatedAt, childActiveTime)
      )
    })
    .sort((first, second) => sortByTimeThenId(first, second))
})

const ungroupedGroup = computed<SessionGroup>(() =>
  buildGroup(UNGROUPED_KEY, null, sortConversations(grouped.value.get(UNGROUPED_KEY) ?? []), 0)
)

const groups = computed(() =>
  ui.appMode === 'chat'
    ? [{ ...ungroupedGroup.value, isCollapsed: false }]
    : [...folderGroups.value, ungroupedGroup.value]
)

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

watch(
  () => chatStore.streamingConversationIds,
  (next, previous) => {
    for (const id of previous ?? []) {
      if (next.has(id)) continue
      const status = chatStore.latestAgentRunsByConversation.get(id)?.status
      if (status === 'running' || status === 'waiting_approval' || status === 'waiting_host')
        endedActivity.add(id)
    }
    if (!document.hidden) void loadActivity()
  }
)

watch(
  () => chatStore.visibleConversationId,
  async (id) => {
    if (!id || !chatStore.activeConversation || ui.activePage === 'favorites') return
    const group = chatStore.activeConversation.folderId ?? UNGROUPED_KEY
    lastOpenedInGroup.set(group, id)
    if (ui.appMode === 'agent' && collapsedFolderIds.value.has(group)) toggleFolder(group)
    await nextTick()
    if (id === chatStore.visibleConversationId)
      document
        .querySelector<HTMLElement>('.sidebar-scroll .session-row.active')
        ?.scrollIntoView({ block: 'nearest' })
  },
  { immediate: true }
)

onMounted(() => {
  document.addEventListener('pointerdown', handleDocumentPointerDown)
  document.addEventListener('keydown', handleDocumentKeydown)
  activityTimer = setInterval(() => {
    if (!document.hidden) void loadActivity()
  }, 4000)
  clockTimer = setInterval(() => {
    now.value = Date.now()
  }, 30000)
  void loadActivity()
})

onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', handleDocumentPointerDown)
  document.removeEventListener('keydown', handleDocumentKeydown)
  clearInterval(activityTimer)
  clearInterval(clockTimer)
  activityRead?.abort()
  endedActivity.clear()
})

async function loadActivity(): Promise<void> {
  if (!services.canLoadBusinessData || activityRead) return
  const controller = new AbortController()
  activityRead = controller
  try {
    const response = await fetch('http://127.0.0.1:8000/api/v1/workbench/activity', {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(3000)])
    })
    if (response.ok && !controller.signal.aborted) {
      const next = (await response.json()) as typeof activity.value
      for (const [id, state] of Object.entries(activity.value)) {
        if ((state.running || state.approvals) && !next[id]?.running && !next[id]?.approvals)
          endedActivity.add(id)
      }
      activity.value = next
      const ids = [...endedActivity].filter((id) => !isRunning(id) && !next[id]?.approvals)
      await Promise.allSettled(
        ids.slice(0, 5).map(async (id) => {
          const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(3000)])
          await chatStore.loadLatestSidebarRun(id, signal)
          if (!signal.aborted) endedActivity.delete(id)
        })
      )
    }
  } catch {
    /* 下一次状态读取会重试。 */
  } finally {
    if (activityRead === controller) activityRead = undefined
  }
}

function isRunning(id: string): boolean {
  return chatStore.streamingConversationIds.has(id) || activity.value[id]?.running === true
}

function approvalsWaiting(id: string): number {
  if (id === activeConversationId.value) {
    const pending =
      chatStore.activeApprovals.filter((item) => item.status === 'pending').length +
      (chatStore.activeQuestion ? 1 : 0)
    if (pending) return pending
  }
  return activity.value[id]?.approvals ?? 0
}

function sessionStatus(id: string): SessionMark {
  const status =
    chatStore.replyOutcomes.get(id) ?? chatStore.latestAgentRunsByConversation.get(id)?.status
  return sessionMark(status, isRunning(id), approvalsWaiting(id))
}

function statusLabel(id: string): string {
  const status = sessionStatus(id)
  if (status === 'blocked') {
    const count = approvalsWaiting(id)
    return count ? `等待审批 · ${count}` : '等待审批'
  }
  if (status === 'running') return '正在运行'
  if (status === 'completed') return '已完成'
  if (status === 'failed') return '运行失败'
  if (status === 'stopped') return '已停止'
  if (status === 'paused') return '已暂停'
  return '空闲'
}

function buildGroup(
  key: string,
  folder: ConversationFolder | null,
  items: Conversation[],
  activeTime: number
): SessionGroup {
  const isCollapsed = collapsedFolderIds.value.has(key)
  const extra = extraCounts.value[key] ?? 0
  const recent = items.filter((item) => item.updatedAt >= now.value - RECENT_WINDOW_MS).length
  const base = Math.min(DEFAULT_VISIBLE, recent) + extra
  const resetKey = `${isCollapsed ? 'folded' : 'open'}|${extra}`
  let mark = watermarks.get(key)
  if (!mark || mark.key !== resetKey) {
    mark = { key: resetKey, value: base }
    watermarks.set(key, mark)
  }
  // 当前会话、置顶会话和有状态的会话必须可见。
  let required = 0
  items.slice(0, REQUIRED_SCAN_LIMIT).forEach((item, index) => {
    if (
      item.id === activeConversationId.value ||
      preferences.has('pinned', item.id) ||
      desktop.unread.includes(item.id) ||
      ['running', 'blocked', 'failed'].includes(sessionStatus(item.id))
    ) {
      required = index + 1
    }
  })
  mark.value = Math.max(mark.value, base, required)
  const count = Math.min(items.length, mark.value)
  const visible = items.slice(0, count)
  // 从搜索打开很早的会话时，只补入目标，不展开其前面的数百行。
  if (
    currentGroupKey.value === key &&
    !visible.some((item) => item.id === activeConversationId.value)
  )
    revealed.set(key, activeConversationId.value)
  const revealedId = revealed.get(key)
  if (revealedId && count < items.length && !visible.some((item) => item.id === revealedId)) {
    const extraRow = items.find((item) => item.id === revealedId)
    if (extraRow) visible.push(extraRow)
  }
  return {
    key,
    folder,
    conversations: items,
    visible,
    hiddenCount: items.length - visible.length,
    extra,
    activeTime,
    isCollapsed
  }
}

function relativeTime(timestamp: number): string {
  const elapsed = Math.max(0, now.value - timestamp)
  const minute = 60_000
  const hour = 60 * minute
  const day = 24 * hour
  const month = 30 * day
  const year = 365 * day
  if (elapsed < minute) return '刚刚'
  if (elapsed < hour) return `${Math.max(1, Math.floor(elapsed / minute))} 分钟`
  if (elapsed < day) return `${Math.floor(elapsed / hour)} 小时`
  if (elapsed < month) return `${Math.floor(elapsed / day)} 天`
  if (elapsed < year) return `${Math.floor(elapsed / month)} 月`
  return `${Math.floor(elapsed / year)} 年`
}

function showMore(key: string): void {
  extraCounts.value = { ...extraCounts.value, [key]: (extraCounts.value[key] ?? 0) + EXPAND_STEP }
}

function collapseExtra(key: string): void {
  revealed.delete(key)
  const next = { ...extraCounts.value }
  delete next[key]
  extraCounts.value = next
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

function sortByTimeThenId(first: SessionGroup, second: SessionGroup): number {
  if (first.activeTime !== second.activeTime) {
    return second.activeTime - first.activeTime
  }

  return first.key.localeCompare(second.key)
}

function getFolderMeta(folder: ConversationFolder): string {
  if (!folder.workspacePath) return '空白项目'
  if (folder.missing) return '目录缺失'
  if (folder.accessStatus === 'denied') return '无访问权限'
  if (folder.accessStatus === 'partial') return '只读'
  return '本地项目'
}

// 侧栏顶部的新建任务，在当前项目中新建会话。
function startNewTask(): void {
  closeMenus()
  chatStore.createConversationInMode()
}

function createInFolder(id: string | null): void {
  closeMenus()
  ui.showPage('chat')
  chatStore.createConversation(id)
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
    enterNewProject(folder.id)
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
    enterNewProject(folder.id)
  } finally {
    isOpeningProject.value = false
  }
}

// 新建或导入项目后直接进入：有会话打开最近的，没有就新建一个。
function enterNewProject(folderId: string): void {
  if (preferences.has('archivedProjects', folderId)) {
    ui.archiveTab = 'projects'
    ui.showPage('archived')
    ui.notify('此项目已归档，可在此恢复')
    return
  }
  const group = groups.value.find((entry) => entry.key === folderId)
  if (group?.isCollapsed) toggleFolder(folderId)
  const target = group ? latestConversation(group) : undefined
  if (target) handleSelectConversation(target.id)
  else createInFolder(folderId)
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

watch(
  () => ui.activePage,
  (page) => {
    if (page !== 'favorites') return
    favoriteQuery.value = ''
    favoriteSortOpen.value = false
  }
)
watch(
  () => (ui.activePage === 'favorites' ? chatStore.visibleConversationId : null),
  (id) => {
    if (id === null) return
    favoriteFilter.value = allFavorites.value.some(
      (entry) => entry.conversation.id === id && entry.archived
    )
      ? 'archived'
      : 'active'
  },
  { immediate: true }
)

function handleSelectConversation(conversationId: string): void {
  closeMenus()
  chatStore.selectConversation(conversationId)
}

function handleSessionKeydown(event: KeyboardEvent, conversationId: string): void {
  if (event.target !== event.currentTarget || event.isComposing) return
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return
  if (event.key !== 'Enter' && event.key !== ' ') return
  event.preventDefault()
  if (!event.repeat) handleSelectConversation(conversationId)
}

function latestConversation(group: SessionGroup): Conversation | undefined {
  const remembered = lastOpenedInGroup.get(group.key)
  const recent = group.conversations.find((item) => item.id === remembered)
  if (recent) return recent
  return group.conversations.reduce<Conversation | undefined>(
    (latest, conversation) =>
      !latest || latest.updatedAt < conversation.updatedAt ? conversation : latest,
    undefined
  )
}

// 点当前项目切换折叠；点其他项目展开并打开它最近使用的会话，空项目不自动新建会话。
function selectProject(key: string): void {
  closeMenus()
  const group = groups.value.find((entry) => entry.key === key)
  if (!group) return
  if (key === currentGroupKey.value) {
    toggleFolder(key)
    return
  }
  if (group.isCollapsed) toggleFolder(key)
  const target = latestConversation(group)
  if (target) handleSelectConversation(target.id)
}

const allFoldersCollapsed = computed(
  () =>
    folderGroups.value.length > 0 &&
    folderGroups.value.every((group) => collapsedFolderIds.value.has(group.key))
)

function toggleAllFolders(): void {
  collapsedFolderIds.value = allFoldersCollapsed.value
    ? new Set()
    : new Set(folderGroups.value.map((group) => group.key))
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
    x: Math.max(6, Math.min(x, window.innerWidth - 212)),
    y: Math.max(6, y)
  }
  openConversationMenuId.value = conversationId
  void nextTick(() => {
    const menu = conversationMenu.value
    if (!menu) return
    // 按菜单实际高度收进窗口内，项目多时菜单自身滚动。
    const bottom = window.innerHeight - 6
    if (menuPosition.value.y + menu.offsetHeight > bottom) {
      menuPosition.value = {
        ...menuPosition.value,
        y: Math.max(6, bottom - menu.offsetHeight)
      }
    }
    menu.querySelector<HTMLButtonElement>('button')?.focus()
  })
}

function toggleConversationPreference(type: 'pinned' | 'archived', item: Conversation): void {
  const enabled = preferences.toggle(type, item.id)
  closeMenus()
  if (type === 'archived' && enabled && item.id === activeConversationId.value) {
    ui.archiveTab = 'conversations'
    ui.showPage('archived')
  }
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

function openProjectMemory(project: MemoryProject): void {
  closeMenus()
  memoryProject.value = project
}

function archiveProject(folder: ConversationFolder): void {
  preferences.setPreference('archivedProjects', folder.id, true)
  closeMenus()
  ui.archiveTab = 'projects'
  ui.showPage('archived')
  ui.notify('项目已归档')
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

// 把会话作为引用放进当前会话的输入框。
function referenceInComposer(item: Conversation): void {
  closeMenus()
  const target = chatStore.activePersistedConversationId
  if (!target) {
    ui.notify('请先打开一个会话。', 'error')
    return
  }
  const problem = useComposerDraftsStore().referenceConversation(target, {
    id: item.id,
    title: item.title
  })
  if (problem) ui.notify(problem, 'error')
  else ui.notify('已在输入框引用这个会话')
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
  favoriteSortOpen.value = false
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
  if (
    editingConversationId.value === conversation.id ||
    (event.target instanceof Element && event.target.closest('button, input'))
  ) {
    event.preventDefault()
    return
  }

  event.dataTransfer?.setData('text/plain', conversation.id)
  event.dataTransfer?.setData(conversationReferenceType, conversation.id)

  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'copyMove'
  }

  draggingConversationId.value = conversation.id
}

function handleConversationDragEnd(): void {
  clearDragState()
}

function dropKey(key: string): string | null {
  return key === UNGROUPED_KEY ? null : key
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
    <section v-if="ui.activePage === 'favorites'" class="favorites-panel" aria-label="收藏会话">
      <header class="favorites-title" data-window-drag>
        {{ favoriteFilter === 'archived' ? '已归档收藏' : '收藏会话' }}
      </header>
      <p class="favorites-hint">
        {{
          favoriteFilter === 'archived'
            ? '已归档的收藏会话会保留在这里，随时可以恢复处理'
            : '点击星标即可收藏会话，方便回顾和后续处理重要事务'
        }}
      </p>
      <label class="favorites-search">
        <Search :size="14" aria-hidden="true" />
        <input
          v-model="favoriteQuery"
          :placeholder="favoriteFilter === 'archived' ? '搜索已归档收藏' : '搜索收藏'"
          :aria-label="favoriteFilter === 'archived' ? '搜索已归档收藏' : '搜索收藏'"
        />
      </label>
      <div class="favorites-sort">
        <button
          type="button"
          class="favorites-sort-button"
          data-sidebar-menu-trigger="favorite-sort"
          aria-haspopup="menu"
          :aria-expanded="favoriteSortOpen"
          :aria-label="`排序方式：${FAVORITE_SORT_LABELS[favoriteSort]}`"
          @click="favoriteSortOpen = !favoriteSortOpen"
        >
          排序：{{ FAVORITE_SORT_LABELS[favoriteSort] }}<ChevronDown :size="13" />
        </button>
        <div
          v-if="favoriteSortOpen"
          class="favorites-sort-menu"
          role="menu"
          data-sidebar-menu="favorite-sort"
        >
          <button
            v-for="[value, label] in FAVORITE_SORT_OPTIONS"
            :key="value"
            type="button"
            role="menuitemradio"
            :aria-checked="favoriteSort === value"
            :class="{ selected: favoriteSort === value }"
            @click="chooseFavoriteSort(value)"
          >
            {{ label }}
          </button>
        </div>
      </div>
      <div class="favorites-list">
        <p v-if="!favoriteSections.length" class="favorites-empty-text">{{ favoriteEmptyText }}</p>
        <template v-for="section in favoriteSections" :key="section.key">
          <p v-if="section.heading" class="favorites-heading">{{ section.heading }}</p>
          <template v-for="entry in section.entries" :key="entry.conversation.id">
            <p v-if="entry.projectHeading" class="favorites-heading">
              {{ entry.projectHeading }}
            </p>
            <div
              class="favorite-row"
              :class="{
                active: chatStore.visibleConversationId === entry.conversation.id,
                'menu-open': openConversationMenuId === entry.conversation.id
              }"
              role="button"
              tabindex="0"
              :aria-current="
                chatStore.visibleConversationId === entry.conversation.id ? 'true' : undefined
              "
              @click="openFavorite(entry.conversation.id)"
              @keydown="handleFavoriteKeydown($event, entry.conversation.id)"
              @contextmenu.prevent="toggleConversationMenu(entry.conversation.id, $event)"
            >
              <span class="favorite-copy">
                <span class="favorite-title">{{ entry.conversation.title }}</span>
                <span
                  v-if="favoriteContext(entry)"
                  class="favorite-context"
                  :title="favoriteContext(entry) ?? undefined"
                  >{{ favoriteContext(entry) }}</span
                >
              </span>
              <button
                type="button"
                class="session-star starred"
                aria-label="取消收藏"
                title="取消收藏"
                aria-pressed="true"
                @click.stop="toggleStar(entry.conversation)"
              >
                <Star :size="15" fill="currentColor" />
              </button>
              <span class="session-actions" @click.stop>
                <span class="session-time">{{ relativeTime(entry.conversation.updatedAt) }}</span>
                <button
                  class="session-more"
                  type="button"
                  data-sidebar-menu-trigger="conversation"
                  :data-sidebar-menu-id="entry.conversation.id"
                  aria-haspopup="menu"
                  :aria-expanded="openConversationMenuId === entry.conversation.id"
                  aria-label="更多会话操作"
                  title="更多会话操作"
                  @click.stop="toggleConversationMenu(entry.conversation.id, $event)"
                >
                  <MoreHorizontal :size="14" />
                </button>
              </span>
            </div>
          </template>
        </template>
      </div>
      <footer class="favorites-footer">
        <button
          v-if="favoriteFilter === 'active'"
          type="button"
          :aria-label="
            archivedFavoriteCount ? `查看已归档收藏（${archivedFavoriteCount}）` : '查看已归档收藏'
          "
          @click="setFavoriteFilter('archived')"
        >
          <Archive :size="14" /><span>已归档</span
          ><small v-if="archivedFavoriteCount">{{ archivedFavoriteCount }}</small>
        </button>
        <button v-else type="button" @click="setFavoriteFilter('active')">
          <ArrowLeft :size="14" /><span>返回收藏会话</span>
        </button>
      </footer>
    </section>

    <template v-else>
      <div class="project-actions">
        <button class="new-task-button" type="button" @click="startNewTask">
          <span class="new-task-icon"><Plus :size="17" :stroke-width="1.75" /></span>
          <span class="new-task-label">{{ ui.appMode === 'chat' ? '新建对话' : '新建任务' }}</span>
          <span class="shortcut" aria-label="⌘N"><kbd>⌘</kbd><kbd>N</kbd></span>
        </button>
        <button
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
          <span>{{ ui.appMode === 'chat' ? '对话历史' : '项目' }}</span>
          <div v-if="ui.appMode === 'agent'" class="project-actions-inline">
            <button
              type="button"
              :title="allFoldersCollapsed ? '展开所有项目' : '折叠所有项目'"
              :aria-label="allFoldersCollapsed ? '展开所有项目' : '折叠所有项目'"
              :disabled="!folderGroups.length"
              @click="toggleAllFolders"
            >
              <ChevronsUpDown v-if="allFoldersCollapsed" :size="15" />
              <ChevronsDownUp v-else :size="15" />
            </button>
            <button
              type="button"
              title="从本地文件夹创建项目"
              aria-label="从本地文件夹创建项目"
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

        <form
          v-if="ui.appMode === 'agent' && isCreatingFolder"
          class="folder-create"
          @submit.prevent="commitCreateFolder"
        >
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
          <article
            v-for="group in groups"
            :key="group.key"
            class="project-block"
            :class="{
              ungrouped: !group.folder,
              'drop-target': draggingConversationId && dragOverFolderId === dropKey(group.key)
            }"
            @dragover="handleDropZoneDragOver(dropKey(group.key), $event)"
            @dragleave="handleDropZoneLeave(dropKey(group.key), $event)"
            @drop="handleDropConversation(dropKey(group.key), $event)"
          >
            <div
              v-if="ui.appMode === 'agent'"
              class="project-row"
              :class="{
                'menu-open': openFolderMenuId === group.key,
                missing: group.folder?.missing
              }"
            >
              <div
                v-if="group.folder && editingFolderId === group.folder.id"
                class="project-editing"
              >
                <FolderOpen :size="16" class="project-icon" aria-hidden="true" />
                <input
                  v-model="editingFolderName"
                  class="inline-title-input"
                  :data-folder-rename-input="group.folder.id"
                  maxlength="50"
                  @blur="commitRenameFolder"
                  @compositionstart="startNamingComposition"
                  @compositionend="endNamingComposition"
                  @keydown="handleRenameFolderKeydown"
                />
              </div>

              <button
                v-else
                class="project-button"
                type="button"
                :aria-expanded="!group.isCollapsed"
                :aria-controls="`project-sessions-${group.key}`"
                :aria-current="group.key === currentGroupKey ? 'true' : undefined"
                :title="group.folder?.workspacePath || group.folder?.name || '未分组的会话'"
                @click="selectProject(group.key)"
              >
                <Inbox v-if="!group.folder" :size="16" class="project-icon" aria-hidden="true" />
                <Folder
                  v-else-if="group.isCollapsed"
                  :size="16"
                  class="project-icon"
                  aria-hidden="true"
                />
                <FolderOpen v-else :size="16" class="project-icon" aria-hidden="true" />
                <span class="project-name">{{ group.folder?.name ?? '未分组' }}</span>
                <small
                  v-if="group.folder"
                  class="project-badge"
                  :class="{
                    missing: group.folder.missing || group.folder.accessStatus === 'denied'
                  }"
                >
                  {{ getFolderMeta(group.folder) }}
                </small>
                <span
                  v-if="group.key === currentGroupKey"
                  class="selected-triangle"
                  aria-hidden="true"
                />
              </button>

              <button
                v-if="group.folder"
                class="project-menu-button"
                type="button"
                data-sidebar-menu-trigger="folder"
                :data-sidebar-menu-id="group.key"
                aria-haspopup="menu"
                :aria-expanded="openFolderMenuId === group.key"
                aria-label="项目菜单"
                title="项目菜单"
                @click.stop="toggleFolderMenu(group.key)"
              >
                <MoreHorizontal :size="13" />
              </button>
              <button
                v-else
                class="project-menu-button project-memory-button"
                type="button"
                aria-label="未分组项目记忆"
                title="项目记忆"
                @click.stop="openProjectMemory({ id: 'ungrouped', name: '未分组' })"
              >
                <Brain :size="13" />
              </button>
              <button
                class="project-add-button"
                type="button"
                :title="group.folder ? `在「${group.folder.name}」中新建会话` : '新建未分组会话'"
                :aria-label="
                  group.folder ? `在「${group.folder.name}」中新建会话` : '新建未分组会话'
                "
                @click.stop="createInFolder(group.folder?.id ?? null)"
              >
                <Plus :size="13" />
              </button>

              <div
                v-if="group.folder && openFolderMenuId === group.key"
                class="row-menu folder-menu"
                data-sidebar-menu="folder"
                :data-sidebar-menu-id="group.key"
                role="menu"
              >
                <button type="button" role="menuitem" @click="startRenameFolder(group.folder)">
                  <Pencil :size="13" />重命名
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
                <button type="button" role="menuitem" @click="openProjectMemory(group.folder)">
                  <Brain :size="13" />项目记忆
                </button>
                <button type="button" role="menuitem" @click="archiveProject(group.folder)">
                  <Archive :size="13" />归档项目
                </button>
                <hr />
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

            <div
              v-if="!group.isCollapsed"
              :id="`project-sessions-${group.key}`"
              class="session-list"
            >
              <div
                v-for="conversation in group.visible"
                :key="conversation.id"
                class="session-row"
                :class="[
                  `status-${sessionStatus(conversation.id)}`,
                  {
                    active: conversation.id === chatStore.visibleConversationId,
                    dragging: draggingConversationId === conversation.id,
                    'menu-open': openConversationMenuId === conversation.id
                  }
                ]"
                role="button"
                tabindex="0"
                :aria-current="
                  conversation.id === chatStore.visibleConversationId ? 'true' : undefined
                "
                :draggable="
                  conversation.mode !== 'chat' && editingConversationId !== conversation.id
                "
                @click="handleSelectConversation(conversation.id)"
                @keydown="handleSessionKeydown($event, conversation.id)"
                @contextmenu.prevent="toggleConversationMenu(conversation.id, $event)"
                @dragstart="handleConversationDragStart($event, conversation)"
                @dragend="handleConversationDragEnd"
              >
                <span class="status-slot" :title="statusLabel(conversation.id)" aria-hidden="true">
                  <Check v-if="sessionStatus(conversation.id) === 'completed'" :size="13" />
                  <X v-else-if="sessionStatus(conversation.id) === 'failed'" :size="13" />
                  <i v-else class="status-ring" />
                </span>
                <span
                  v-if="sessionStatus(conversation.id) !== 'idle'"
                  class="visually-hidden"
                  role="status"
                >
                  {{ statusLabel(conversation.id) }}
                </span>
                <Pin
                  v-if="preferences.has('pinned', conversation.id)"
                  class="session-pin"
                  :size="13"
                  aria-label="已置顶"
                />
                <input
                  v-if="editingConversationId === conversation.id"
                  v-model="editingTitle"
                  class="inline-title-input"
                  :data-rename-input="conversation.id"
                  maxlength="100"
                  @click.stop
                  @blur="commitRenameConversation"
                  @compositionstart="startNamingComposition"
                  @compositionend="endNamingComposition"
                  @keydown.stop="handleRenameConversationKeydown"
                />
                <span
                  v-else
                  class="session-title"
                  :title="statusLabel(conversation.id) || conversation.title"
                  @dblclick.stop="startRenameConversation(conversation)"
                  >{{ conversation.title }}</span
                >
                <button
                  v-if="editingConversationId !== conversation.id"
                  type="button"
                  class="session-star"
                  :class="{ starred: preferences.isStarred(conversation.id) }"
                  :aria-label="preferences.isStarred(conversation.id) ? '取消收藏' : '收藏会话'"
                  :title="preferences.isStarred(conversation.id) ? '取消收藏' : '收藏会话'"
                  :aria-pressed="preferences.isStarred(conversation.id)"
                  @click.stop="toggleStar(conversation)"
                  @dblclick.stop
                >
                  <Star
                    :size="15"
                    :fill="preferences.isStarred(conversation.id) ? 'currentColor' : 'none'"
                  />
                </button>
                <span
                  v-if="editingConversationId !== conversation.id"
                  class="session-actions"
                  @click.stop
                >
                  <span
                    class="session-time"
                    :title="`最后更新：${new Date(conversation.updatedAt).toLocaleString('zh-CN')}`"
                    >{{ relativeTime(conversation.updatedAt) }}</span
                  >
                  <button
                    class="session-more"
                    type="button"
                    data-sidebar-menu-trigger="conversation"
                    :data-sidebar-menu-id="conversation.id"
                    aria-haspopup="menu"
                    :aria-expanded="openConversationMenuId === conversation.id"
                    aria-label="更多会话操作"
                    title="更多会话操作"
                    @click.stop="toggleConversationMenu(conversation.id, $event)"
                  >
                    <MoreHorizontal :size="14" />
                  </button>
                </span>
              </div>

              <div v-if="group.hiddenCount > 0 || group.extra > 0" class="session-controls">
                <button v-if="group.hiddenCount > 0" type="button" @click="showMore(group.key)">
                  展开其余 {{ group.hiddenCount }} 个会话
                </button>
                <button v-if="group.extra > 0" type="button" @click="collapseExtra(group.key)">
                  收起
                </button>
              </div>
              <div v-if="group.folder && !group.conversations.length" class="session-empty">
                暂无会话
              </div>
            </div>
          </article>
        </div>
      </section>
    </template>

    <section v-if="pendingDeleteConversation" class="sidebar-confirm" role="dialog">
      <h2>删除会话？</h2>
      <p>该操作会永久删除此会话及其消息记录，无法撤销。</p>
      <div>
        <button type="button" @click="cancelDeleteConversation">取消</button>
        <button type="button" class="danger" @click="confirmDeleteConversation">确认删除</button>
      </div>
    </section>

    <section v-if="pendingDeleteFolder" class="folder-delete-confirm" role="dialog">
      <h2>解散项目？</h2>
      <p>只会解散项目，会话将移回未分组，不会删除会话。</p>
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
        <button role="menuitem" @click="toggleConversationPreference('pinned', menuConversation)">
          <PinOff v-if="preferences.has('pinned', menuConversation.id)" :size="13" />
          <Pin v-else :size="13" />
          {{ preferences.has('pinned', menuConversation.id) ? '取消置顶' : '置顶会话' }}
        </button>
        <button role="menuitem" @click="toggleStar(menuConversation)">
          <Star
            :size="13"
            :fill="preferences.isStarred(menuConversation.id) ? 'currentColor' : 'none'"
          />
          {{ preferences.isStarred(menuConversation.id) ? '取消收藏' : '收藏会话' }}
        </button>
        <button role="menuitem" @click="startRenameConversation(menuConversation)">
          <Pencil :size="13" />重命名
        </button>
        <button
          v-if="menuConversation.id !== chatStore.activePersistedConversationId"
          role="menuitem"
          @click="referenceInComposer(menuConversation)"
        >
          <MessagesSquare :size="13" />在输入框引用
        </button>
        <button role="menuitem" @click="toggleConversationPreference('archived', menuConversation)">
          <Archive :size="13" />{{
            preferences.has('archived', menuConversation.id) ? '恢复到侧栏' : '归档'
          }}
        </button>
        <button role="menuitem" @click="exportMarkdown(menuConversation)">
          <FileDown :size="13" />导出 Markdown
        </button>
        <template v-if="menuConversation.mode !== 'chat'">
          <button
            role="menuitem"
            :disabled="!menuConversation.workspacePath"
            @click="copyWorkspace(menuConversation)"
          >
            <Copy :size="13" />复制工作区路径
          </button>
          <hr />
          <p class="menu-label"><FolderInput :size="13" />迁移到其他项目</p>
          <button
            v-for="folder in activeFolders"
            :key="folder.id"
            role="menuitem"
            class="menu-indent"
            :disabled="menuConversation.folderId === folder.id"
            @click="handleMoveConversation(menuConversation, folder.id)"
          >
            {{ folder.name }}
          </button>
          <button
            role="menuitem"
            class="menu-indent"
            :disabled="menuConversation.folderId === null"
            @click="handleMoveConversation(menuConversation, null)"
          >
            未分组
          </button>
        </template>
        <hr />
        <button class="danger" role="menuitem" @click="requestDeleteConversation(menuConversation)">
          <Trash2 :size="13" />删除会话
        </button>
      </div>
    </Teleport>
    <footer v-if="ui.activePage !== 'favorites'" class="project-footer">
      <button
        :aria-label="archivedCount ? `查看已归档（${archivedCount}）` : '查看已归档'"
        @click="ui.showPage('archived')"
      >
        <Archive :size="15" />已归档<small v-if="archivedCount">{{ archivedCount }}</small>
      </button>
    </footer>
    <ProjectMemoryDialog
      :project-id="memoryProject?.id ?? null"
      :project-name="memoryProject?.name ?? ''"
      @close="memoryProject = null"
    />
  </aside>
</template>

<style scoped>
/* 侧栏整体 */
.app-sidebar {
  box-sizing: border-box;
  display: flex;
  height: 100%;
  min-width: 0;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
  border: 0;
  background: var(--ui-sidebar);
  padding: calc(var(--window-titlebar-inset, 0px) + 12px) 10px 10px;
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

.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}

/* 新建任务与搜索 */
.new-task-button {
  display: flex;
  min-width: 0;
  height: 40px;
  align-items: center;
  gap: 10px;
  padding: 0 12px;
  border: 0.5px solid rgba(var(--ui-text-rgb), 0.08);
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.04);
  box-shadow: 0 1px 2px rgb(0 0 0 / 0.05);
  color: var(--ui-text);
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color 150ms ease,
    border-color 150ms ease,
    transform 150ms ease;
}
.new-task-button:hover {
  border-color: rgba(var(--ui-text-rgb), 0.13);
  background: rgba(var(--ui-text-rgb), 0.07);
}
.new-task-button:active {
  transform: scale(0.985);
}
.new-task-icon {
  display: flex;
  width: 18px;
  height: 18px;
  flex: none;
  align-items: center;
  justify-content: center;
  color: rgba(var(--ui-text-rgb), 0.6);
}
.new-task-label {
  min-width: 0;
  flex: 1;
  overflow: hidden;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.shortcut {
  display: inline-flex;
  flex: none;
  gap: 2px;
}
.shortcut kbd {
  display: inline-flex;
  height: 20px;
  min-width: 16px;
  align-items: center;
  justify-content: center;
  padding: 0 4px;
  border-radius: 4px;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-muted);
  font-family: system-ui;
  font-size: 11px;
}
.project-actions {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 40px;
  gap: 8px;
}
.project-search {
  display: flex;
  min-width: 0;
  height: 40px;
  align-items: center;
  justify-content: center;
  border: 0.5px solid rgba(var(--ui-text-rgb), 0.08);
  border-radius: 6px;
  background: rgba(var(--ui-text-rgb), 0.04);
  color: var(--ui-text);
  cursor: pointer;
}
.project-search:hover {
  background: rgba(var(--ui-text-rgb), 0.07);
}
@media (prefers-reduced-motion: reduce) {
}

/* 项目区标题 */
.conversation-section {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 8px;
  overflow: hidden;
}
.project-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--ui-muted);
  font-size: 13px;
  padding: 8px 6px 4px;
}
.project-actions-inline {
  display: flex;
  gap: 3px;
}
.project-heading button {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: var(--ui-muted);
  cursor: pointer;
  padding: 3px;
}
.project-heading button:hover:enabled {
  background: var(--ui-hover);
  color: var(--ui-text);
}
.project-heading button:disabled {
  cursor: default;
  opacity: 0.4;
}
.folder-create {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 5px;
  padding: 0 4px;
}
.folder-create input {
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  height: 30px;
  border: 1px solid var(--ui-border);
  border-radius: 7px;
  background: var(--ui-surface);
  color: var(--ui-text);
  outline: none;
  padding: 0 8px;
}
.folder-create input:focus {
  border-color: var(--ui-accent);
}
.folder-create button {
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: var(--ui-hover);
  color: var(--ui-text);
  cursor: pointer;
  font-size: 11px;
  padding: 0 7px;
}
.folder-create button:disabled {
  color: var(--ui-subtle);
  cursor: default;
}

.sidebar-scroll {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
  overflow-y: auto;
  padding-right: 2px;
}

/* 项目行：整行点击；当前项目显示三角；新建按钮常驻，菜单悬停出现。 */
.project-block {
  display: flex;
  min-width: 0;
  flex-direction: column;
  border-radius: 6px;
}
.project-block.drop-target {
  background: rgba(var(--ui-accent-rgb), 0.12);
}
.project-row {
  position: relative;
  min-width: 0;
}
.project-button,
.project-editing {
  display: flex;
  width: 100%;
  min-width: 0;
  min-height: 34px;
  align-items: center;
  gap: 4px;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-text);
  padding: 6px 48px 6px 6px;
  text-align: left;
}
.project-button {
  cursor: pointer;
  transition:
    background-color 100ms ease,
    color 100ms ease;
}
.project-button:hover {
  background: rgba(var(--ui-text-rgb), 0.025);
}
.project-icon {
  flex: 0 0 auto;
  color: rgba(var(--ui-text-rgb), 0.55);
}
.project-name {
  min-width: 0;
  overflow: hidden;
  font-size: 14px;
  line-height: 1.43;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.project-badge {
  flex: 0 0 auto;
  margin-left: 2px;
  border-radius: 4px;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-secondary);
  font-size: 10px;
  line-height: 16px;
  padding: 0 4px;
}
.project-badge.missing {
  color: var(--ui-danger);
}
.selected-triangle {
  flex: 0 0 auto;
  width: 0;
  height: 0;
  margin-left: 5px;
  border-top: 5px solid transparent;
  border-bottom: 5px solid transparent;
  border-right: 7px solid currentColor;
}
.project-add-button,
.project-menu-button {
  position: absolute;
  top: 50%;
  display: grid;
  width: 20px;
  height: 20px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.3);
  cursor: pointer;
  transform: translateY(-50%);
  transition:
    background-color 100ms ease,
    color 100ms ease,
    opacity 100ms ease;
}
.project-add-button {
  right: 0;
}
.project-menu-button {
  right: 22px;
  opacity: 0;
}
.project-row:hover .project-menu-button,
.project-row.menu-open .project-menu-button,
.project-menu-button:focus-visible,
.project-memory-button {
  opacity: 1;
}
.project-add-button:hover,
.project-menu-button:hover,
.project-row.menu-open .project-menu-button {
  background: rgba(var(--ui-text-rgb), 0.055);
  color: rgba(var(--ui-text-rgb), 0.65);
}
.project-row.missing .project-name {
  color: var(--ui-danger);
}

/* 会话行：左侧状态点，右侧相对时间，悬停时换成更多菜单。 */
.session-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 1px 0 4px 20px;
}
.session-row {
  position: relative;
  display: flex;
  min-width: 0;
  min-height: 32px;
  align-items: center;
  gap: 4px;
  border-radius: 6px;
  color: rgba(var(--ui-text-rgb), 0.9);
  cursor: pointer;
  outline: none;
  padding: 6px 4px;
  transition: background-color 100ms ease;
}
.session-row:hover {
  background: rgba(var(--ui-text-rgb), 0.03);
}
.session-row.active {
  background: rgba(var(--ui-text-rgb), 0.08);
  color: var(--ui-text);
  box-shadow: inset 2px 0 0 var(--ui-accent);
}
.session-row.status-blocked {
  background: rgba(249, 115, 22, 0.08);
  color: var(--ui-text);
}
.session-row:focus-visible {
  outline: 2px solid var(--ui-focus);
  outline-offset: -2px;
}
.session-row.dragging {
  opacity: 0.44;
}
.status-slot {
  display: flex;
  width: 13px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  color: var(--ui-muted);
}
.status-ring {
  box-sizing: border-box;
  width: 9px;
  height: 9px;
  border: 1.5px solid currentColor;
  border-radius: 50%;
}
.status-blocked .status-slot {
  color: var(--ui-warning);
}
.status-running .status-ring {
  border-inline-end-color: transparent;
  border-bottom-color: transparent;
  color: var(--ui-info);
}
.status-completed .status-slot {
  color: var(--ui-success);
}
.status-failed .status-slot {
  color: var(--ui-danger);
}
.status-stopped .status-ring,
.status-paused .status-ring {
  border-style: dashed;
}
@media (prefers-reduced-motion: no-preference) {
  .status-running .status-ring {
    animation: status-spin 900ms linear infinite;
  }
  .status-slot > svg {
    animation: status-settle 160ms cubic-bezier(0.23, 1, 0.32, 1);
  }
}
@keyframes status-spin {
  to {
    transform: rotate(1turn);
  }
}
@keyframes status-settle {
  from {
    opacity: 0;
    transform: scale(0.9);
  }
}
.session-pin {
  flex: 0 0 auto;
  color: rgba(var(--ui-text-rgb), 0.45);
}
.session-title {
  min-width: 0;
  flex: 0 1 auto;
  overflow: hidden;
  font-size: 14px;
  line-height: 1.43;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.session-actions {
  position: relative;
  display: block;
  min-width: 22px;
  height: 22px;
  flex: 0 0 auto;
  margin-left: auto;
}

/* 星标紧跟标题：未收藏时悬停才出现，已收藏常显琥珀色。 */
.session-star {
  display: inline-flex;
  width: 24px;
  height: 24px;
  flex: 0 0 auto;
  align-items: center;
  justify-content: center;
  margin: -4px 0;
  border: 0;
  border-radius: 4px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.45);
  cursor: pointer;
  opacity: 0;
  padding: 0;
  transition:
    opacity 100ms ease,
    background-color 100ms ease,
    color 100ms ease;
}
.session-row:hover .session-star,
.session-row:focus-within .session-star,
.session-star:focus-visible {
  opacity: 1;
}
.session-star:hover {
  background: rgba(var(--ui-text-rgb), 0.055);
  color: rgba(var(--ui-text-rgb), 0.7);
}
.session-star.starred,
.session-star.starred:hover {
  background: transparent;
  color: #f59e0b;
  opacity: 1;
}
.session-time {
  display: block;
  color: var(--ui-note);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  line-height: 22px;
  text-align: right;
  white-space: nowrap;
  transition: opacity 100ms ease;
}
.session-more {
  position: absolute;
  top: 0;
  right: 0;
  display: grid;
  width: 22px;
  height: 22px;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.35);
  cursor: pointer;
  opacity: 0;
  pointer-events: none;
  transition:
    opacity 100ms ease,
    background-color 100ms ease,
    color 100ms ease;
}
.session-row:hover .session-time,
.session-row:focus-within .session-time,
.session-row.menu-open .session-time {
  opacity: 0;
}
.session-row:hover .session-more,
.session-row:focus-within .session-more,
.session-row.menu-open .session-more {
  opacity: 1;
  pointer-events: auto;
}
.session-more:hover,
.session-row.menu-open .session-more {
  background: rgba(var(--ui-text-rgb), 0.08);
  color: rgba(var(--ui-text-rgb), 0.7);
}
.inline-title-input {
  box-sizing: border-box;
  min-width: 0;
  flex: 1;
  border: 0;
  border-bottom: 1px solid rgba(var(--ui-accent-rgb), 0.5);
  background: transparent;
  color: var(--ui-text);
  font-size: 14px;
  line-height: 1.43;
  outline: none;
  padding: 0 2px;
}
.session-controls {
  display: flex;
  height: 28px;
  align-items: center;
  gap: 12px;
  margin: 0 4px 0 -2px;
}
.session-controls button {
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ui-note);
  cursor: pointer;
  font-size: 12px;
  line-height: 20px;
  padding: 0;
  text-align: left;
  transition: color 100ms ease;
}
.session-controls button:hover {
  color: rgba(var(--ui-text-rgb), 0.7);
}
.session-empty {
  padding: 2px 10px;
  color: var(--ui-muted);
  font-size: 12px;
  user-select: none;
}

/* 菜单 */
.row-menu {
  position: absolute;
  top: 32px;
  right: 4px;
  z-index: 30;
  display: grid;
  min-width: 176px;
  gap: 1px;
  border: 1px solid var(--ui-border);
  border-radius: 8px;
  background: var(--ui-elevated, var(--ui-bg));
  box-shadow: 0 16px 38px rgba(0, 0, 0, 0.34);
  padding: 2px;
}
.row-menu.conversation-menu {
  position: fixed;
  z-index: 360;
  width: 200px;
  max-height: calc(100vh - 12px);
  overflow: auto;
}
.row-menu button {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 8px;
  overflow: hidden;
  border: 0;
  border-radius: 5px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  font-size: 12px;
  padding: 5px 8px;
  text-align: left;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.row-menu button:hover:not(:disabled),
.row-menu button:focus-visible {
  background: rgba(var(--ui-text-rgb), 0.07);
  outline: none;
}
.row-menu button:disabled {
  cursor: default;
  opacity: 0.42;
}
.row-menu button.danger {
  color: var(--ui-danger);
}
.row-menu button.menu-indent {
  padding-left: 29px;
}
.row-menu hr {
  width: 100%;
  height: 1px;
  margin: 2px 0;
  border: 0;
  background: var(--ui-border);
}
.menu-label {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  color: var(--ui-muted);
  font-size: 12px;
  padding: 5px 8px 3px;
}

/* 删除确认 */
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

/* 底部 */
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
  cursor: pointer;
  font-size: 13px;
  padding: 8px;
}
.project-footer button small {
  color: var(--ui-subtle);
  font-size: 12px;
}

/* 收藏列表使用独立的侧栏宽度和分组间距。 */
.favorites-panel {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
}
.favorites-title {
  display: flex;
  height: 40px;
  flex-shrink: 0;
  align-items: center;
  padding: 0 12px;
  color: var(--ui-text);
  font-size: 13px;
  font-weight: 600;
  letter-spacing: -0.01em;
}
.favorites-hint {
  margin: 0;
  padding: 12px 16px 8px;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
  line-height: 20px;
}
.favorites-search {
  display: flex;
  height: 36px;
  align-items: center;
  gap: 8px;
  margin: 0 8px 8px;
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.045);
  color: rgba(var(--ui-text-rgb), 0.4);
  padding: 0 8px;
}
.favorites-search:focus-within {
  box-shadow: 0 0 0 1px rgba(var(--ui-accent-rgb), 0.3);
}
.favorites-search input {
  min-width: 0;
  flex: 1;
  border: 0;
  background: transparent;
  color: var(--ui-text);
  font-size: 13px;
  outline: none;
}
.favorites-search input::placeholder {
  color: rgba(var(--ui-text-rgb), 0.35);
}
.favorites-sort {
  position: relative;
  padding: 0 8px 8px;
}
.favorites-sort-button {
  display: inline-flex;
  height: 40px;
  align-items: center;
  gap: 6px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.7);
  cursor: pointer;
  font-size: 13px;
  padding: 0 8px;
}
.favorites-sort-button:hover {
  background: rgba(var(--ui-text-rgb), 0.055);
  color: var(--ui-text);
}
.favorites-sort-menu {
  position: absolute;
  top: 42px;
  left: 8px;
  z-index: 20;
  width: 144px;
  border: 0.5px solid rgba(var(--ui-text-rgb), 0.1);
  border-radius: 8px;
  background: var(--ui-elevated, var(--ui-surface));
  box-shadow: var(--ui-shadow);
  padding: 4px;
}
.favorites-sort-menu button {
  display: flex;
  width: 100%;
  height: 40px;
  align-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.65);
  cursor: pointer;
  font-size: 13px;
  padding: 0 8px;
  text-align: left;
}
.favorites-sort-menu button:hover {
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-text);
}
.favorites-sort-menu button.selected {
  background: rgba(var(--ui-text-rgb), 0.1);
  color: var(--ui-text);
  font-weight: 500;
}
.favorites-list {
  min-height: 0;
  flex: 1;
  overflow-y: auto;
  padding: 0 8px 12px;
}
.favorites-empty-text {
  margin: 0;
  padding: 24px 16px;
  color: var(--ui-muted);
  font-size: 12px;
  line-height: 20px;
  text-align: center;
}
.favorites-heading {
  margin: 0;
  padding: 8px 8px 4px;
  color: rgba(var(--ui-text-rgb), 0.45);
  font-size: 13px;
  font-weight: 600;
  line-height: 20px;
  user-select: none;
}
.favorite-row {
  display: grid;
  min-height: 56px;
  grid-template-columns: minmax(0, 1fr) 24px auto;
  align-items: center;
  column-gap: 8px;
  border-radius: 8px;
  color: rgba(var(--ui-text-rgb), 0.9);
  cursor: pointer;
  outline: none;
  padding: 8px;
  transition: background-color 100ms ease;
}
.favorite-row:hover {
  background: rgba(var(--ui-text-rgb), 0.03);
}
.favorite-row.active {
  background: rgba(var(--ui-text-rgb), 0.08);
  color: var(--ui-text);
}
.favorite-row:focus-visible {
  box-shadow: inset 0 0 0 1px rgba(var(--ui-accent-rgb), 0.55);
}
.favorite-copy {
  display: flex;
  min-width: 0;
  min-height: 40px;
  flex-direction: column;
  justify-content: center;
  gap: 2px;
}
.favorite-title,
.favorite-context {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.favorite-title {
  font-size: 14px;
  line-height: 20px;
}
.favorite-context {
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 13px;
  line-height: 20px;
}
.favorite-row .session-actions {
  width: 40px;
}
.favorite-row:hover .session-time,
.favorite-row:focus-within .session-time,
.favorite-row.menu-open .session-time {
  opacity: 0;
}
.favorite-row:hover .session-more,
.favorite-row:focus-within .session-more,
.favorite-row.menu-open .session-more {
  opacity: 1;
  pointer-events: auto;
}
.favorites-footer {
  flex-shrink: 0;
  padding: 8px;
}
.favorites-footer button {
  display: flex;
  width: 100%;
  height: 40px;
  align-items: center;
  gap: 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
  cursor: pointer;
  font-size: 14px;
  font-weight: 500;
  padding: 0 8px;
  text-align: left;
}
.favorites-footer button:hover {
  background: rgba(var(--ui-text-rgb), 0.04);
  color: rgba(var(--ui-text-rgb), 0.75);
}
.favorites-footer span {
  min-width: 0;
  flex: 1;
}
.favorites-footer small {
  color: rgba(var(--ui-text-rgb), 0.35);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
@media (hover: none), (any-pointer: coarse) {
  .project-add-button,
  .project-menu-button,
  .project-heading button,
  .session-star,
  .session-more,
  .new-task,
  .project-search {
    min-width: 44px;
    min-height: 44px;
  }
  .project-row,
  .session-row,
  .session-actions,
  .project-button {
    min-height: 44px;
  }
  .session-actions {
    min-width: 44px;
  }
  .project-button {
    padding-right: 90px;
  }
  .project-menu-button {
    right: 44px;
  }
  .session-time {
    display: none;
  }
  .session-star,
  .session-more,
  .project-menu-button {
    opacity: 1;
    pointer-events: auto;
    color: var(--ui-secondary);
  }
}
</style>
