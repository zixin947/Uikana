<script setup lang="ts">
import { computed, ref, type Component } from 'vue'
import {
  Blocks,
  Bookmark,
  CalendarDays,
  Check,
  Clock,
  House,
  LibraryBig,
  PanelLeft,
  UserRound
} from '@lucide/vue'
import ObsidianIcon from './ObsidianIcon.vue'
import { useChatStore } from '../../stores/chat'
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

// 顺序与 参考应用 一致：日程、Obsidian、收藏、知识库（参考应用 的记忆位）、定时任务、MCP/Skills。
const tools: RailItem[] = [
  { id: 'calendar', label: '日程', icon: CalendarDays },
  { id: 'vault', label: 'Obsidian', tooltip: 'Obsidian 笔记与文档', icon: ObsidianIcon },
  { id: 'favorites', label: '收藏', tooltip: '收藏会话', icon: Bookmark },
  { id: 'rag', label: '知识库', icon: LibraryBig, settings: true },
  { id: 'automations', label: '定时任务', icon: Clock },
  { id: 'extensions', label: 'MCP/Skills', icon: Blocks, settings: true }
]

// 首页（会话页）上是侧栏开关，其他页面上变成返回首页。
const onHome = computed(() => ui.activePage === 'chat')

function isActive(item: RailItem): boolean {
  if (item.settings) return settings.isSettingsOpen && ui.settingsPage === item.id
  return ui.activePage === item.id
}

function openFavorites(): void {
  const activeId = chatStore.activeConversationId
  const keepOpen =
    !!activeId && preferences.isStarred(activeId) && !preferences.has('archived', activeId)
  ui.openFavorites(keepOpen ? activeId : null)
}

function open(item: RailItem): void {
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
        title="展开或收起侧边栏"
        aria-label="展开或收起侧边栏"
        @click="ui.toggleSidebar"
      >
        <span class="rail-icon"><PanelLeft /></span>
      </button>
      <button
        v-else
        class="rail-entry"
        title="返回首页"
        aria-label="返回首页"
        @click="ui.showPage('chat')"
      >
        <span class="rail-icon"><House /></span>
      </button>
    </div>
    <nav class="rail-group">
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
        @click="openSettings('account')"
      >
        <UserRound :size="16" />
      </button>
    </footer>
  </aside>
</template>
<style scoped>
/* 尺寸与 参考应用 的 sidebar-rail 一致：60px 宽，38px 按钮，间距 4px。 */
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
@media (max-height: 640px) {
  .rail-group {
    gap: 2px;
  }
  .rail-entry {
    height: 32px;
  }
}
</style>
