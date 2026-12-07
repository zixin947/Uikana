<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch, type Component } from 'vue'
import {
  Archive,
  Blocks,
  Bookmark,
  CalendarDays,
  Check,
  Clock,
  Folder,
  FolderOpen,
  GitBranch,
  GitFork,
  House,
  LayoutGrid,
  LibraryBig,
  ListTodo,
  MessageCircle,
  PanelLeft,
  Search,
  Settings,
  SquarePen,
  Terminal
} from '@lucide/vue'
import ObsidianIcon from './ObsidianIcon.vue'
import { useChatStore, type ConversationFolder } from '../../stores/chat'
import { useConversationPreferencesStore } from '../../stores/conversationPreferences'
import { useInterfaceStore } from '../../stores/interface'
import { useSettingsStore } from '../../stores/settings'
import { useServicesStore } from '../../stores/services'

interface RailItem {
  id: string
  label: string
  tooltip?: string
  icon: Component
  settings?: boolean
}

const ui = useInterfaceStore()
const chatStore = useChatStore()
const preferences = useConversationPreferencesStore()
const settings = useSettingsStore()
const services = useServicesStore()
const favoriteDropActive = ref(false)

// 依次展示日程、Obsidian、收藏、知识库、定时任务和 MCP/Skills。
const tools: RailItem[] = [
  { id: 'terminal-input', label: '终端', icon: Terminal },
  { id: 'child-sessions', label: '子会话', icon: GitFork },
  { id: 'project-teams', label: '项目团队', icon: GitBranch },
  { id: 'todos', label: '待办', icon: ListTodo },
  { id: 'calendar', label: '日程', icon: CalendarDays },
  { id: 'vault', label: 'Obsidian', tooltip: 'Obsidian 笔记与文档', icon: ObsidianIcon },
  { id: 'favorites', label: '收藏', tooltip: '收藏会话', icon: Bookmark },
  { id: 'rag', label: '知识库', icon: LibraryBig, settings: true },
  { id: 'automations', label: '定时任务', icon: Clock },
  { id: 'extensions', label: 'MCP/Skills', icon: Blocks, settings: true }
]
const collapsedTools: RailItem[] = [...tools, { id: 'archived', label: '已归档', icon: Archive }]

// 首页（会话页）上是侧栏开关，其他页面上变成返回首页。
const onHome = computed(() => ['chat', 'chat-mode'].includes(ui.activePage))
// 侧栏收起时，导航栏补上新建任务、项目、搜索，工具收进一个弹出菜单。
const sidebarCollapsed = computed(() => onHome.value && !ui.sidebarVisible)
const popover = ref<{ kind: 'projects' | 'tools'; top: number; left: number } | null>(null)
const openingProject = ref(false)

const projects = computed(() =>
  chatStore.folders
    .filter((folder) => !preferences.has('archivedProjects', folder.id))
    .sort((first, second) => second.updatedAt - first.updatedAt)
)

function togglePopover(kind: 'projects' | 'tools', event: MouseEvent): void {
  if (popover.value?.kind === kind) {
    popover.value = null
    return
  }
  const rect = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const top = Math.max(8, Math.min(rect.top, window.innerHeight - 380))
  popover.value = { kind, top, left: rect.right + 10 }
}

function closeOnEscape(event: KeyboardEvent): void {
  if (event.key === 'Escape') popover.value = null
}
watch(popover, (value) => {
  if (value) window.addEventListener('keydown', closeOnEscape)
  else window.removeEventListener('keydown', closeOnEscape)
})
watch(sidebarCollapsed, () => (popover.value = null))
onBeforeUnmount(() => window.removeEventListener('keydown', closeOnEscape))

function newTask(): void {
  popover.value = null
  chatStore.createConversationInMode()
}

function openSearch(): void {
  popover.value = null
  ui.paletteOpen = true
}

function projectMeta(folder: ConversationFolder): string {
  if (!folder.workspacePath) return '空白项目'
  if (folder.missing) return '目录缺失'
  return '本地项目'
}

// 打开项目里最近的会话；空项目新建一个会话。
function enterProject(folderId: string): void {
  popover.value = null
  if (preferences.has('archivedProjects', folderId)) {
    ui.archiveTab = 'projects'
    ui.showPage('archived')
    ui.notify('此项目已归档，可在此恢复')
    return
  }
  const latest = chatStore.conversations
    .filter(
      (item) =>
        !item.parentId && item.folderId === folderId && !preferences.has('archived', item.id)
    )
    .reduce<(typeof chatStore.conversations)[number] | undefined>(
      (best, item) => (!best || best.updatedAt < item.updatedAt ? item : best),
      undefined
    )
  ui.showPage('chat')
  if (latest) chatStore.selectConversation(latest.id)
  else chatStore.createConversation(folderId)
}

async function importProject(): Promise<void> {
  if (openingProject.value) return
  openingProject.value = true
  try {
    const folder = await chatStore.importWorkspaceFolder()
    if (folder) enterProject(folder.id)
  } finally {
    openingProject.value = false
  }
}

function isActive(item: RailItem): boolean {
  if (item.settings) return settings.isSettingsOpen && ui.settingsPage === item.id
  return ui.activePage === item.id
}

function openFavorites(): void {
  const item = chatStore.activeConversation
  const keepOpen =
    item && preferences.isStarred(item.id) && !preferences.isConversationArchived(item)
  ui.openFavorites(keepOpen ? item.id : null)
}

function open(item: RailItem): void {
  popover.value = null
  if (item.settings) {
    ui.settingsPage = item.id
    settings.openSettings()
  } else if (item.id === 'favorites') openFavorites()
  else ui.showPage(item.id)
}

function openSettings(page: string): void {
  ui.settingsPage = page
  settings.openSettings()
}

// 把侧栏会话拖到收藏图标上即可收藏。
function draggingText(event: DragEvent): boolean {
  return !!event.dataTransfer && Array.from(event.dataTransfer.types).includes('text/plain')
}

function handleFavoriteDragOver(event: DragEvent): void {
  if (!draggingText(event)) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'
  favoriteDropActive.value = true
}

function handleFavoriteDragLeave(event: DragEvent): void {
  const target = event.currentTarget as HTMLElement
  if (!target.contains(event.relatedTarget as Node | null)) favoriteDropActive.value = false
}

function handleFavoriteDrop(event: DragEvent): void {
  favoriteDropActive.value = false
  const id = event.dataTransfer?.getData('text/plain') ?? ''
  const conversation = chatStore.conversations.find((item) => item.id === id)
  if (!conversation) return
  event.preventDefault()
  if (preferences.isStarred(id)) {
    ui.notify('该会话已在收藏中')
    return
  }
  preferences.setStarred(id, true)
  ui.notify('已收藏会话')
}
</script>
<template>
  <aside class="icon-rail" aria-label="应用导航">
    <div class="rail-group rail-top">
      <button
        v-if="onHome"
        class="rail-entry"
        :title="sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'"
        :aria-label="sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'"
        @click="ui.toggleSidebar"
      >
        <span class="rail-icon"><PanelLeft /></span>
      </button>
      <button
        v-else
        class="rail-entry"
        title="返回首页"
        aria-label="返回首页"
        @click="ui.setAppMode(ui.appMode)"
      >
        <span class="rail-icon"><House /></span>
      </button>
      <button
        class="rail-entry"
        :title="ui.appMode === 'chat' ? '切换到 Agent' : '切换到 Chat'"
        :aria-label="ui.appMode === 'chat' ? '切换到 Agent' : '切换到 Chat'"
        :data-active="ui.activePage === 'chat-mode' ? 'true' : undefined"
        @click="ui.setAppMode(ui.appMode === 'chat' ? 'agent' : 'chat')"
      >
        <span class="rail-icon"><MessageCircle /></span>
      </button>
    </div>
    <nav v-if="sidebarCollapsed" class="rail-group">
      <button class="rail-entry" title="新建任务" aria-label="新建任务" @click="newTask">
        <span class="rail-icon"><SquarePen /></span>
      </button>
      <button
        v-if="ui.appMode === 'agent'"
        class="rail-entry"
        title="查看项目"
        aria-label="查看项目"
        :aria-expanded="popover?.kind === 'projects'"
        :data-active="popover?.kind === 'projects' ? 'true' : undefined"
        @click="togglePopover('projects', $event)"
      >
        <span class="rail-icon"><Folder /></span>
      </button>
      <button class="rail-entry" title="搜索" aria-label="搜索" @click="openSearch">
        <span class="rail-icon"><Search /></span>
      </button>
      <button
        class="rail-entry"
        title="工作区工具"
        aria-label="工作区工具"
        :aria-expanded="popover?.kind === 'tools'"
        :data-active="popover?.kind === 'tools' || tools.some(isActive) ? 'true' : undefined"
        @click="togglePopover('tools', $event)"
      >
        <span class="rail-icon"><LayoutGrid /></span>
      </button>
    </nav>
    <nav v-else class="rail-group">
      <button
        v-for="item in tools"
        :key="item.id"
        class="rail-entry"
        :title="
          item.id === 'favorites' && favoriteDropActive
            ? '收藏此会话'
            : (item.tooltip ?? item.label)
        "
        :aria-label="item.id === 'favorites' && favoriteDropActive ? '收藏此会话' : item.label"
        :data-active="isActive(item) ? 'true' : undefined"
        :class="{ 'drop-active': item.id === 'favorites' && favoriteDropActive }"
        @click="open(item)"
        @dragenter="item.id === 'favorites' && handleFavoriteDragOver($event)"
        @dragover="item.id === 'favorites' && handleFavoriteDragOver($event)"
        @dragleave="item.id === 'favorites' && handleFavoriteDragLeave($event)"
        @drop="item.id === 'favorites' && handleFavoriteDrop($event)"
      >
        <span class="rail-icon" :class="{ 'obsidian-icon': item.id === 'vault' }">
          <Bookmark
            v-if="item.id === 'favorites'"
            :fill="favoriteDropActive ? 'currentColor' : 'none'"
          />
          <component :is="item.icon" v-else />
        </span>
      </button>
    </nav>
    <footer class="rail-group">
      <button
        class="rail-entry"
        :class="{ healthy: services.overall === 'ready' }"
        :title="`服务状态 ${services.overall}`"
        aria-label="查看服务状态"
        @click="openSettings('updates')"
      >
        <span class="rail-icon"><Check /></span>
      </button>
      <button
        class="rail-entry rail-avatar"
        title="设置"
        aria-label="打开设置"
        @click="openSettings('model')"
      >
        <Settings :size="16" />
      </button>
    </footer>
    <Teleport to="body">
      <div v-if="popover" class="rail-popover-scrim" @click.self="popover = null">
        <section
          class="rail-popover"
          :class="popover.kind"
          :style="{ top: `${popover.top}px`, left: `${popover.left}px` }"
          role="menu"
          :aria-label="popover.kind === 'projects' ? '项目' : '工作区工具'"
        >
          <template v-if="popover.kind === 'projects'">
            <header>
              <span>AGENT 模式 · 项目</span>
              <button
                type="button"
                title="打开本地项目"
                aria-label="打开本地项目"
                :disabled="openingProject"
                @click="importProject"
              >
                <FolderOpen :size="15" />
              </button>
            </header>
            <div class="popover-list">
              <button
                v-for="folder in projects"
                :key="folder.id"
                type="button"
                role="menuitem"
                class="project-item"
                :title="folder.workspacePath || folder.name"
                @click="enterProject(folder.id)"
              >
                <Folder :size="16" />
                <span class="project-name">{{ folder.name }}</span>
                <small>{{ projectMeta(folder) }}</small>
              </button>
              <p v-if="!projects.length" class="popover-empty">还没有项目</p>
            </div>
          </template>
          <template v-else>
            <button
              v-for="item in collapsedTools"
              :key="item.id"
              type="button"
              role="menuitem"
              class="tool-item"
              :data-active="isActive(item) ? 'true' : undefined"
              @click="open(item)"
            >
              <span class="rail-icon" :class="{ 'obsidian-icon': item.id === 'vault' }">
                <component :is="item.icon" />
              </span>
              <span>{{ item.label }}</span>
            </button>
          </template>
        </section>
      </div>
    </Teleport>
  </aside>
</template>
<style scoped>
/* 导航栏宽 60px，按钮宽 38px，间距 4px。 */
.icon-rail {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 60px;
  flex: 0 0 60px;
  min-height: 0;
  padding: calc(var(--window-titlebar-inset, 0px) + 12px) 11px 8px;
  background: var(--ui-rail);
}
.icon-rail::after {
  content: '';
  position: absolute;
  top: var(--window-titlebar-inset, 0px);
  right: 0;
  bottom: 0;
  width: 1px;
  background: var(--ui-border);
  pointer-events: none;
}
.rail-group {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}
.rail-top {
  padding-bottom: 9px;
  margin-bottom: 4px;
  border-bottom: 1px solid rgba(var(--ui-text-rgb), 0.06);
}
nav.rail-group {
  min-height: 0;
  overflow-y: auto;
}
footer.rail-group {
  margin-top: auto;
  padding-top: 8px;
}
.rail-entry {
  position: relative;
  display: flex;
  width: 38px;
  height: 38px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  padding: 0;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.56);
  transition:
    background-color 150ms ease,
    color 150ms ease,
    transform 150ms ease;
}
.rail-entry:hover {
  background: rgba(var(--ui-text-rgb), 0.055);
  color: rgba(var(--ui-text-rgb), 0.82);
}
.rail-entry:active {
  transform: scale(0.96);
}
.rail-entry:focus-visible {
  outline: 2px solid rgba(var(--ui-accent-rgb), 0.6);
  outline-offset: 2px;
}
.rail-entry[data-active='true'],
.rail-entry.healthy {
  background: rgba(var(--ui-text-rgb), 0.1);
  color: var(--ui-text);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.05);
}
.rail-entry.drop-active {
  border: 1px solid rgba(245, 159, 10, 0.75);
  background: rgba(245, 159, 10, 0.15);
  color: #f59f0a;
  transform: scale(1.06);
}
.rail-icon {
  display: flex;
  width: 22px;
  height: 22px;
  align-items: center;
  justify-content: center;
}
.rail-icon > :deep(svg) {
  width: 20px;
  height: 20px;
  stroke-width: 1.75;
}
.rail-icon.obsidian-icon > :deep(svg) {
  width: 18px;
  height: 18px;
  translate: 0 -0.5px;
}
.rail-avatar {
  width: 30px;
  height: 30px;
  margin: 4px 0;
  border: 1px solid var(--ui-border);
  border-radius: 999px;
  background: var(--ui-accent-soft);
  color: var(--ui-text);
}
.rail-popover-scrim {
  position: fixed;
  inset: 0;
  z-index: 400;
}
.rail-popover {
  position: absolute;
  display: flex;
  flex-direction: column;
  padding: 6px;
  border: 1px solid var(--ui-border);
  border-radius: 12px;
  background: var(--ui-elevated);
  box-shadow: var(--ui-shadow);
  color: var(--ui-text);
}
.rail-popover.projects {
  width: 280px;
  max-height: 360px;
}
.rail-popover.tools {
  width: 180px;
}
.rail-popover header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 4px 6px 8px;
  color: var(--ui-subtle);
  font-size: 11px;
  font-weight: 600;
  letter-spacing: 0.04em;
}
.rail-popover header button {
  display: grid;
  width: 26px;
  height: 26px;
  place-items: center;
  padding: 0;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
}
.rail-popover header button:hover:enabled {
  background: rgba(var(--ui-text-rgb), 0.07);
  color: var(--ui-text);
}
.popover-list {
  min-height: 0;
  overflow-y: auto;
}
.project-item,
.tool-item {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 8px;
  padding: 7px 8px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 13px;
  text-align: left;
}
.project-item:hover,
.tool-item:hover,
.tool-item[data-active='true'] {
  background: rgba(var(--ui-text-rgb), 0.06);
}
.project-item > svg {
  flex: none;
  color: rgba(var(--ui-text-rgb), 0.55);
}
.project-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.project-item small {
  flex: none;
  padding: 1px 6px;
  border-radius: 5px;
  background: rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-subtle);
  font-size: 11px;
}
.tool-item .rail-icon {
  width: 18px;
  height: 18px;
  color: rgba(var(--ui-text-rgb), 0.65);
}
.tool-item .rail-icon > :deep(svg) {
  width: 17px;
  height: 17px;
}
.popover-empty {
  margin: 0;
  padding: 16px 8px;
  color: var(--ui-subtle);
  font-size: 12px;
  text-align: center;
}
@media (max-height: 640px) {
  .rail-group {
    gap: 2px;
  }
  .rail-entry {
    height: 32px;
  }
}
</style>
