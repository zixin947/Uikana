<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Archive, MessageSquare, Plus, X } from '@lucide/vue'
import { useTabMotion } from '../../lib/tabMotion'
import { useChatStore } from '../../stores/chat'
import { useConversationPreferencesStore } from '../../stores/conversationPreferences'
import { useDesktopFeaturesStore } from '../../stores/desktopFeatures'

const chat = useChatStore()
const preferences = useConversationPreferencesStore()
const desktop = useDesktopFeaturesStore()
const conversations = computed(() => new Map(chat.conversations.map((item) => [item.id, item])))
const tabs = computed(() =>
  desktop.openedTabs.flatMap((id) => {
    const item = conversations.value.get(id)
    if (!item) return []
    const archived = preferences.isConversationArchived(item)
    return !archived || id === chat.visibleConversationId ? [{ item, archived }] : []
  })
)
const ids = computed(() => tabs.value.map(({ item }) => item.id))
const { strip, focusTab, reorder } = useTabMotion(ids, () => chat.visibleConversationId)
const focusedId = ref('')
const tabStop = computed(() => {
  if (ids.value.includes(focusedId.value)) return focusedId.value
  if (ids.value.includes(chat.activeConversationId)) return chat.activeConversationId
  return ids.value[0]
})
const dragType = 'application/x-uikana-session-tab'
const dragging = ref('')
const dragTarget = ref('')

watch(
  () => chat.activeConversationId,
  (id) => {
    if (id && !desktop.openedTabs.includes(id)) desktop.openedTabs = [...desktop.openedTabs, id]
  },
  { immediate: true }
)
watch(conversations, (items) => {
  const remaining = desktop.openedTabs.filter((id) => items.has(id))
  if (remaining.length !== desktop.openedTabs.length) desktop.openedTabs = remaining
})

function createConversation(): void {
  chat.createConversationInMode()
}
function activate(id: string): void {
  if (id !== chat.visibleConversationId) chat.selectConversation(id)
}
function close(id: string): void {
  const index = ids.value.indexOf(id)
  const next = ids.value[index + 1] ?? ids.value[index - 1]
  if (index < 0 || !next) return
  desktop.openedTabs = desktop.openedTabs.filter((item) => item !== id)
  if (id === chat.activeConversationId) activate(next)
  void nextTick(() => focusTab(next))
}

function move(id: string, destination: number): void {
  const order = [...ids.value]
  const from = order.indexOf(id)
  if (from < 0 || from === destination || destination < 0 || destination >= order.length) return
  order.splice(from, 1)
  order.splice(destination, 0, id)
  // 只交换可见位置，保留已归档会话在持久化列表中的位置。
  const visible = new Set(order)
  let index = 0
  void reorder(id, () => {
    desktop.openedTabs = desktop.openedTabs.map((key) => (visible.has(key) ? order[index++] : key))
  })
}

function keyboard(event: KeyboardEvent, id: string): void {
  if (
    event.defaultPrevented ||
    event.isComposing ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey
  )
    return
  const step = event.key === 'ArrowLeft' ? -1 : event.key === 'ArrowRight' ? 1 : 0
  if (step) {
    event.preventDefault()
    const next = ids.value.indexOf(id) + step
    if (event.altKey) move(id, next)
    else focusTab(ids.value[(next + ids.value.length) % ids.value.length])
    return
  }
  if (event.altKey) return
  if (event.key === 'Home' || event.key === 'End') {
    event.preventDefault()
    focusTab(ids.value[event.key === 'Home' ? 0 : ids.value.length - 1])
  } else if (event.key === 'Delete' && !event.repeat) {
    event.preventDefault()
    close(id)
  }
}

function start(event: DragEvent, id: string): void {
  if (!event.dataTransfer) return
  event.dataTransfer.effectAllowed = 'move'
  event.dataTransfer.setData(dragType, id)
  dragging.value = id
}
function over(event: DragEvent, target: string): void {
  if (!dragging.value || !event.dataTransfer) return
  event.preventDefault()
  event.dataTransfer.dropEffect = 'move'
  dragTarget.value = dragging.value === target ? '' : target
}
function leaveStrip(event: DragEvent): void {
  if (event.relatedTarget instanceof Node && strip.value?.contains(event.relatedTarget)) return
  dragTarget.value = ''
}
function end(): void {
  dragging.value = ''
  dragTarget.value = ''
}
function drop(event: DragEvent, target: string): void {
  const id = event.dataTransfer?.getData(dragType)
  if (id && id === dragging.value) move(id, ids.value.indexOf(target))
  end()
}
</script>

<template>
  <nav class="session-tab-bar" aria-label="已打开的会话" data-window-drag>
    <div
      ref="strip"
      class="session-tabs"
      role="tablist"
      aria-label="会话标签"
      @dragleave="leaveStrip"
    >
      <span ref="indicator" class="tab-indicator" aria-hidden="true" hidden />
      <div
        v-for="({ item: tab, archived }, index) in tabs"
        :key="tab.id"
        ref="tabNodes"
        class="session-tab"
        role="presentation"
        :data-tab-id="tab.id"
        :class="{
          active: tab.id === chat.visibleConversationId,
          'drop-before': tab.id === dragTarget && ids.indexOf(dragging) > index,
          'drop-after': tab.id === dragTarget && ids.indexOf(dragging) < index
        }"
        draggable="true"
        @dragstart="start($event, tab.id)"
        @dragover="over($event, tab.id)"
        @dragend="end"
        @drop.prevent="drop($event, tab.id)"
      >
        <button
          class="tab-select"
          role="tab"
          :tabindex="tabStop === tab.id ? 0 : -1"
          :title="`${tab.title}${archived ? ' · 已归档' : ''} · Alt + ← / → 移动标签`"
          :aria-selected="tab.id === chat.visibleConversationId"
          aria-keyshortcuts="Alt+ArrowLeft Alt+ArrowRight Delete"
          aria-description="左右方向键浏览，回车切换，Alt 加左右方向键移动，Delete 关闭"
          @focus="focusedId = tab.id"
          @blur="focusedId = ''"
          @keydown="keyboard($event, tab.id)"
          @click="activate(tab.id)"
        >
          <Archive v-if="archived" :size="13" aria-label="已归档" />
          <MessageSquare v-else :size="13" />
          <span>{{ tab.title }}</span>
          <i v-if="desktop.unread.includes(tab.id)" class="tab-unread" aria-label="有未读结果"></i>
        </button>
        <button
          class="tab-close"
          tabindex="-1"
          :aria-label="`关闭标签 ${tab.title}`"
          :disabled="tabs.length === 1"
          @click="close(tab.id)"
        >
          <X :size="12" />
        </button>
      </div>
    </div>
    <button class="new-tab" title="新建会话" aria-label="新建会话" @click="createConversation">
      <Plus :size="15" />
    </button>
  </nav>
</template>

<style scoped>
.session-tab-bar {
  display: flex;
  align-items: stretch;
  min-width: 0;
  height: var(--ui-header-height);
  padding-left: var(--window-leading-inset, 0px);
  flex-shrink: 0;
  background: var(--ui-sidebar);
  border-bottom: 1px solid var(--ui-border);
}
.session-tabs {
  display: flex;
  position: relative;
  min-width: 0;
  overflow: auto hidden;
  overscroll-behavior-x: contain;
  scroll-snap-type: x proximity;
}
.tab-indicator {
  position: absolute;
  z-index: 1;
  top: 0;
  left: 0;
  width: 1px;
  height: 2px;
  background: var(--ui-accent);
  transform-origin: left;
  pointer-events: none;
}
@media (prefers-reduced-motion: no-preference) {
  .tab-indicator {
    transition: transform var(--motion-panel) var(--motion-ease);
  }
}
.session-tab {
  display: flex;
  align-items: center;
  flex: 0 0 auto;
  scroll-snap-align: start;
  max-width: 210px;
  min-width: 110px;
  border-right: 1px solid var(--ui-border);
  padding: 0 6px;
}
.session-tab.active {
  background: var(--ui-bg);
  color: var(--ui-accent);
}
.session-tab.drop-before {
  box-shadow: inset 2px 0 var(--ui-info);
}
.session-tab.drop-after {
  box-shadow: inset -2px 0 var(--ui-info);
}
.tab-select {
  display: flex;
  flex: 1 1 auto;
  align-items: center;
  gap: 8px;
  border: 0;
  background: transparent;
  color: inherit;
  min-width: 0;
  height: 100%;
  font-size: 12px;
}
.tab-select:focus-visible,
.tab-close:focus-visible {
  outline-offset: -3px;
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
