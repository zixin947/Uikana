<script setup lang="ts">
import { computed, watch } from 'vue'
import { Archive, MessageSquare, Plus, X } from '@lucide/vue'
import { useChatStore } from '../../stores/chat'
import { useConversationPreferencesStore } from '../../stores/conversationPreferences'
import { useDesktopFeaturesStore } from '../../stores/desktopFeatures'

const chat = useChatStore()
const preferences = useConversationPreferencesStore()
const desktop = useDesktopFeaturesStore()
const opened = computed({
  get: () => desktop.openedTabs,
  set: (value) => {
    desktop.openedTabs = value
  }
})
const tabs = computed(() =>
  opened.value.flatMap((id) => {
    const item = chat.conversations.find((candidate) => candidate.id === id)
    if (!item) return []
    const archived = preferences.isConversationArchived(item)
    return !archived || id === chat.visibleConversationId ? [{ item, archived }] : []
  })
)
watch(
  () => chat.activeConversationId,
  (id) => {
    if (id && !opened.value.includes(id)) opened.value = [...opened.value, id]
  },
  { immediate: true }
)
watch(
  () => chat.conversations.map((item) => item.id),
  (ids) => {
    opened.value = opened.value.filter((id) => ids.includes(id))
  }
)
function createConversation(): void {
  chat.createConversationInMode()
}
function activate(id: string): void {
  chat.selectConversation(id)
}
function close(id: string): void {
  const index = tabs.value.findIndex(({ item }) => item.id === id)
  const next = tabs.value[index + 1]?.item.id || tabs.value[index - 1]?.item.id
  if (id === chat.activeConversationId && !next) return
  opened.value = opened.value.filter((item) => item !== id)
  if (id === chat.activeConversationId && next) activate(next)
}
function start(event: DragEvent, id: string): void {
  event.dataTransfer?.setData('application/x-uikana-session-tab', id)
}
function drop(event: DragEvent, target: string): void {
  const id = event.dataTransfer?.getData('application/x-uikana-session-tab')
  if (!id || id === target || !opened.value.includes(id)) return
  const remaining = opened.value.filter((item) => item !== id)
  remaining.splice(remaining.indexOf(target), 0, id)
  opened.value = remaining
}
</script>

<template>
  <nav class="session-tabs" aria-label="已打开的会话" data-window-drag>
    <div
      v-for="{ item: tab, archived } in tabs"
      :key="tab.id"
      class="session-tab"
      :class="{ active: tab.id === chat.visibleConversationId }"
      draggable="true"
      @dragstart="start($event, tab.id)"
      @dragover.prevent
      @drop.prevent="drop($event, tab.id)"
    >
      <button
        class="tab-select"
        :title="archived ? tab.title + ' · 已归档' : tab.title"
        :aria-current="tab.id === chat.visibleConversationId ? 'page' : undefined"
        @click="activate(tab.id)"
      >
        <Archive v-if="archived" :size="13" aria-label="已归档" />
        <MessageSquare v-else :size="13" />
        <span>{{ tab.title }}</span>
        <i v-if="desktop.unread.includes(tab.id)" class="tab-unread" aria-label="有未读结果"></i>
      </button>
      <button
        class="tab-close"
        :aria-label="`关闭标签 ${tab.title}`"
        :disabled="tabs.length === 1"
        @click="close(tab.id)"
      >
        <X :size="12" />
      </button>
    </div>
    <button class="new-tab" title="新建会话" aria-label="新建会话" @click="createConversation">
      <Plus :size="15" />
    </button>
  </nav>
</template>

<style scoped>
.session-tabs {
  display: flex;
  align-items: stretch;
  min-width: 0;
  overflow-x: auto;
  height: var(--ui-header-height);
  padding-left: var(--window-leading-inset, 0px);
  flex-shrink: 0;
  background: var(--ui-sidebar);
  border-bottom: 1px solid var(--ui-border);
}
.session-tab {
  display: flex;
  align-items: center;
  flex: 0 0 auto;
  max-width: 210px;
  min-width: 110px;
  border-right: 1px solid var(--ui-border);
  padding: 0 6px;
}
.session-tab.active {
  background: var(--ui-bg);
  color: var(--ui-accent);
  box-shadow: inset 0 2px var(--ui-accent);
}
.tab-select {
  display: flex;
  align-items: center;
  gap: 8px;
  border: 0;
  background: transparent;
  color: inherit;
  min-width: 0;
  height: 100%;
  font-size: 12px;
}
.tab-select span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tab-unread {
  flex: 0 0 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--ui-info);
}
.tab-select svg {
  flex-shrink: 0;
}
.tab-close,
.new-tab {
  border: 0;
  color: var(--ui-muted);
  background: transparent;
  display: grid;
  place-items: center;
  padding: 6px;
  border-radius: 5px;
}
.tab-close:hover,
.new-tab:hover {
  background: var(--ui-hover);
}
.tab-close:disabled {
  visibility: hidden;
}
.new-tab {
  margin: 5px;
  min-width: 28px;
}
</style>
