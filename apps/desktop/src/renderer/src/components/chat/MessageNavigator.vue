<script setup lang="ts">
import { Search, UserRound, Bot, AlertTriangle } from '@lucide/vue'
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import type { ChatMessage } from '../../stores/chat'

const props = defineProps<{
  messages: ChatMessage[]
  scrollContainer: HTMLElement | null
}>()

interface NavigatorItem {
  id: string
  role: ChatMessage['role']
  preview: string
}

const MIN_ITEMS = 1
const MAX_BARS = 20
const BAR_SPACING = 8

const isOpen = ref(false)
const isLeaving = ref(false)
const isDragging = ref(false)
const query = ref('')
const canScroll = ref(false)
const visibleIds = ref<Set<string>>(new Set())
const centerVisibleId = ref('')
const scrollTop = ref(0)
const scrollHeight = ref(1)
const clientHeight = ref(1)
const panelListRef = ref<HTMLElement | null>(null)
const trackRef = ref<HTMLElement | null>(null)

let closeTimer: number | undefined
let fadeTimer: number | undefined
let openTimer: number | undefined
let resizeObserver: ResizeObserver | undefined
let boundContainer: HTMLElement | undefined

const items = computed<NavigatorItem[]>(() =>
  props.messages.map((message) => ({
    id: message.id,
    role: message.role,
    preview: createPreview(message)
  }))
)

const filteredItems = computed(() => {
  const text = query.value.trim().toLowerCase()

  if (!text) {
    return items.value
  }

  return items.value.filter((item) => item.preview.toLowerCase().includes(text))
})

const anchorId = computed(() => {
  if (
    centerVisibleId.value &&
    filteredItems.value.some((item) => item.id === centerVisibleId.value)
  ) {
    return centerVisibleId.value
  }

  return filteredItems.value.find((item) => visibleIds.value.has(item.id))?.id ?? ''
})

const shouldShow = computed(() => items.value.length >= MIN_ITEMS && canScroll.value)
const barCount = computed(() => Math.min(items.value.length, MAX_BARS))
const thumbHeightPct = computed(() => {
  const ratio = scrollHeight.value > 0 ? Math.min(clientHeight.value / scrollHeight.value, 1) : 1
  return Math.max(10, ratio * 100)
})
const thumbTopPct = computed(() => {
  const range = scrollHeight.value - clientHeight.value
  return range > 0 ? (scrollTop.value / range) * (100 - thumbHeightPct.value) : 0
})

function createPreview(message: ChatMessage): string {
  const text = message.content.replace(/\s+/g, ' ').trim()

  if (text) {
    return text
  }

  if (message.attachments?.length) {
    return message.attachments.map((attachment) => attachment.name).join(', ')
  }

  return message.role === 'assistant' ? 'Thinking...' : '(空消息)'
}

function getRoleName(role: ChatMessage['role']): string {
  if (role === 'assistant') {
    return 'Uikana'
  }

  return role === 'user' ? 'USER' : 'SYSTEM'
}

function getOffsetTopRelativeTo(node: HTMLElement, container: HTMLElement): number {
  let top = 0
  let current: HTMLElement | null = node

  while (current && current !== container) {
    top += current.offsetTop
    current = current.offsetParent as HTMLElement | null
  }

  return top
}

function updateScrollState(): void {
  const container = props.scrollContainer

  if (!container) {
    canScroll.value = false
    return
  }

  scrollTop.value = container.scrollTop
  scrollHeight.value = Math.max(container.scrollHeight, 1)
  clientHeight.value = Math.max(container.clientHeight, 1)
  canScroll.value = container.scrollHeight > container.clientHeight + 10

  const viewportCenter = container.scrollTop + container.clientHeight / 2
  const nextVisibleIds = new Set<string>()
  let nextCenterId = ''

  container.querySelectorAll<HTMLElement>('[data-message-id]').forEach((node) => {
    const id = node.dataset.messageId

    if (!id) {
      return
    }

    const top = getOffsetTopRelativeTo(node, container)
    const bottom = top + node.offsetHeight

    if (bottom > container.scrollTop && top < container.scrollTop + container.clientHeight) {
      nextVisibleIds.add(id)
    }

    if (!nextCenterId && top <= viewportCenter && bottom > viewportCenter) {
      nextCenterId = id
    }
  })

  visibleIds.value = nextVisibleIds
  centerVisibleId.value = nextCenterId
}

function bindContainer(): void {
  const container = props.scrollContainer

  if (!container) {
    return
  }

  if (boundContainer === container) {
    updateScrollState()
    return
  }

  unbindContainer()
  boundContainer = container
  container.addEventListener('scroll', updateScrollState, { passive: true })
  resizeObserver = new ResizeObserver(updateScrollState)
  resizeObserver.observe(container)
  updateScrollState()
}

function unbindContainer(): void {
  boundContainer?.removeEventListener('scroll', updateScrollState)
  resizeObserver?.disconnect()
  resizeObserver = undefined
  boundContainer = undefined
}

function openPanel(): void {
  window.clearTimeout(closeTimer)
  window.clearTimeout(fadeTimer)
  isLeaving.value = false

  if (isOpen.value || openTimer) {
    return
  }

  openTimer = window.setTimeout(() => {
    isOpen.value = true
    openTimer = undefined
  }, 180)
}

function closePanel(): void {
  window.clearTimeout(openTimer)
  openTimer = undefined

  if (!isOpen.value) {
    return
  }

  closeTimer = window.setTimeout(() => {
    isLeaving.value = true
    fadeTimer = window.setTimeout(() => {
      isOpen.value = false
      isLeaving.value = false
    }, 80)
  }, 40)
}

function jumpToMessage(messageId: string): void {
  const container = props.scrollContainer

  if (!container) {
    return
  }

  const target = container.querySelector<HTMLElement>(
    `[data-message-id="${CSS.escape(messageId)}"]`
  )

  if (!target) {
    return
  }

  const offsetTop = getOffsetTopRelativeTo(target, container)
  const targetHeight = target.offsetHeight
  const viewportHeight = container.clientHeight
  const destination =
    targetHeight < viewportHeight ? offsetTop - (viewportHeight - targetHeight) / 2 : offsetTop - 32

  container.scrollTo({ top: Math.max(0, destination), behavior: 'smooth' })
  isOpen.value = false
}

function handleTrackPointerDown(event: PointerEvent): void {
  if (event.target !== event.currentTarget) {
    return
  }

  const container = props.scrollContainer
  const track = trackRef.value

  if (!container || !track) {
    return
  }

  const rect = track.getBoundingClientRect()
  const ratio = (event.clientY - rect.top) / rect.height
  const targetTop = ratio * (container.scrollHeight - container.clientHeight)
  container.scrollTo({ top: Math.max(0, targetTop), behavior: 'smooth' })
}

function handleThumbPointerDown(event: PointerEvent): void {
  event.preventDefault()
  event.stopPropagation()

  const container = props.scrollContainer
  const track = trackRef.value

  if (!container || !track) {
    return
  }

  const activeContainer = container
  isDragging.value = true
  const startY = event.clientY
  const startScrollTop = activeContainer.scrollTop
  const trackHeight = track.clientHeight
  const range = activeContainer.scrollHeight - activeContainer.clientHeight
  const thumbHeight = Math.max(
    trackHeight * 0.1,
    (activeContainer.clientHeight / activeContainer.scrollHeight) * trackHeight
  )
  const trackRange = trackHeight - thumbHeight

  function handlePointerMove(moveEvent: PointerEvent): void {
    moveEvent.preventDefault()
    const delta = moveEvent.clientY - startY
    const scrollDelta = trackRange > 0 ? (delta / trackRange) * range : 0
    activeContainer.scrollTop = Math.max(0, Math.min(range, startScrollTop + scrollDelta))
  }

  function handlePointerUp(): void {
    isDragging.value = false
    document.removeEventListener('pointermove', handlePointerMove)
    document.removeEventListener('pointerup', handlePointerUp)
    document.body.style.userSelect = ''
    document.body.style.cursor = ''
  }

  document.body.style.userSelect = 'none'
  document.body.style.cursor = 'grabbing'
  document.addEventListener('pointermove', handlePointerMove)
  document.addEventListener('pointerup', handlePointerUp)
}

function barGroup(index: number): NavigatorItem[] {
  const start = Math.floor((index * items.value.length) / barCount.value)
  const end = Math.floor(((index + 1) * items.value.length) / barCount.value)
  return items.value.slice(start, end)
}

watch(
  () => props.scrollContainer,
  () => {
    unbindContainer()
    nextTick(() => bindContainer())
  },
  { flush: 'post' }
)

watch(
  () => props.messages.length,
  () => {
    nextTick(() => updateScrollState())
  },
  { flush: 'post' }
)

watch(isOpen, async (open) => {
  if (!open) {
    query.value = ''
    return
  }

  await nextTick()
  const panelList = panelListRef.value
  const target = panelList?.querySelector<HTMLElement>('[data-navigator-anchor="true"]')

  if (!panelList || !target) {
    return
  }

  const offset = target.offsetTop - (panelList.clientHeight - target.offsetHeight) / 2
  panelList.scrollTo({ top: Math.max(0, offset), behavior: 'auto' })
})

onMounted(() => {
  bindContainer()
  nextTick(() => updateScrollState())
})

onUnmounted(() => {
  unbindContainer()
  window.clearTimeout(closeTimer)
  window.clearTimeout(fadeTimer)
  window.clearTimeout(openTimer)
})
</script>

<template>
  <div v-if="shouldShow" class="message-navigator" aria-label="消息导航">
    <div class="navigator-minimap">
      <section
        v-if="isOpen"
        class="navigator-panel"
        :class="{ leaving: isLeaving }"
        @mouseenter="openPanel"
        @mouseleave="closePanel"
      >
        <header class="navigator-panel-header">
          <span>消息导航</span>
          <span>{{ visibleIds.size }}/{{ items.length }}</span>
        </header>

        <label class="navigator-search">
          <Search :size="14" />
          <input v-model="query" type="search" placeholder="搜索消息..." />
        </label>

        <div ref="panelListRef" class="navigator-list">
          <p v-if="!filteredItems.length" class="navigator-empty">未找到匹配消息</p>

          <button
            v-for="item in filteredItems"
            :key="item.id"
            type="button"
            class="navigator-item"
            :class="{ visible: visibleIds.has(item.id) }"
            :data-navigator-anchor="item.id === anchorId ? 'true' : undefined"
            @click="jumpToMessage(item.id)"
          >
            <UserRound v-if="item.role === 'user'" :size="16" />
            <Bot v-else-if="item.role === 'assistant'" :size="16" />
            <AlertTriangle v-else :size="16" />

            <span>
              <strong>{{ getRoleName(item.role) }}</strong>
              <small>{{ item.preview }}</small>
            </span>
          </button>
        </div>
      </section>

      <div
        class="navigator-bars"
        :style="{ height: `${barCount * BAR_SPACING}px` }"
        @mouseenter="openPanel"
        @mouseleave="closePanel"
      >
        <span
          v-for="(_, index) in barCount"
          :key="index"
          class="navigator-bar"
          :class="{
            visible: barGroup(index).some((item) => visibleIds.has(item.id)),
            user: barGroup(index).some((item) => item.role === 'user')
          }"
          :style="{ top: `${((index + 0.5) / barCount) * 100}%` }"
        />
      </div>
    </div>

    <div class="navigator-progress">
      <div ref="trackRef" class="navigator-track" @pointerdown="handleTrackPointerDown">
        <div
          class="navigator-thumb"
          :class="{ dragging: isDragging }"
          :style="{ height: `${thumbHeightPct}%`, top: `${thumbTopPct}%` }"
          @pointerdown="handleThumbPointerDown"
        />
      </div>
    </div>
  </div>
</template>

<style scoped>
.message-navigator {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  z-index: 20;
  display: flex;
  pointer-events: none;
}

.navigator-minimap {
  display: flex;
  align-items: flex-start;
  height: 100%;
}

.navigator-panel {
  display: flex;
  width: 280px;
  max-height: min(420px, 60vh);
  margin-top: 12px;
  margin-right: 4px;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid rgba(var(--ui-text-rgb), 0.08);
  border-radius: 8px;
  background: rgba(var(--ui-text-rgb), 0.98);
  box-shadow: 0 18px 44px rgba(0, 0, 0, 0.34);
  pointer-events: auto;
  transform-origin: top right;
  animation: navigator-in 150ms ease both;
}

.navigator-panel.leaving {
  animation: navigator-out 80ms ease both;
}

.navigator-panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-muted);
  font-size: 12px;
  font-weight: 700;
  padding: 8px 12px;
}

.navigator-panel-header span:last-child {
  color: var(--ui-subtle);
  font-size: 11px;
  font-weight: 500;
}

.navigator-search {
  position: relative;
  display: flex;
  align-items: center;
  border-bottom: 1px solid rgba(var(--ui-text-rgb), 0.06);
  color: var(--ui-subtle);
  padding: 6px 8px;
}

.navigator-search svg {
  position: absolute;
  left: 16px;
}

.navigator-search input {
  width: 100%;
  height: 28px;
  border: 1px solid rgba(var(--ui-text-rgb), 0.08);
  border-radius: 7px;
  background: rgba(var(--ui-text-rgb), 0.03);
  color: var(--ui-text);
  font-size: 12px;
  outline: none;
  padding: 0 8px 0 28px;
}

.navigator-search input:focus {
  border-color: rgba(var(--ui-accent-rgb), 0.38);
}

.navigator-list {
  display: flex;
  min-height: 0;
  flex: 1;
  flex-direction: column;
  gap: 2px;
  overflow-y: auto;
  padding: 6px;
}

.navigator-empty {
  margin: 0;
  color: var(--ui-subtle);
  font-size: 12px;
  padding: 24px 0;
  text-align: center;
}

.navigator-item {
  display: flex;
  width: 100%;
  align-items: flex-start;
  gap: 8px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--ui-text);
  cursor: pointer;
  padding: 7px 8px;
  text-align: left;
}

.navigator-item:hover,
.navigator-item.visible {
  background: rgba(var(--ui-accent-rgb), 0.12);
}

.navigator-item svg {
  margin-top: 2px;
  flex: 0 0 auto;
  color: var(--ui-accent);
}

.navigator-item span {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.navigator-item strong {
  color: var(--ui-subtle);
  font-size: 10px;
  letter-spacing: 0;
}

.navigator-item small {
  display: -webkit-box;
  overflow: hidden;
  color: var(--ui-text);
  font-size: 12px;
  line-height: 1.35;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 3;
}

.navigator-bars {
  position: relative;
  width: 24px;
  margin-top: 12px;
  flex: 0 0 auto;
  pointer-events: auto;
}

.navigator-bar {
  position: absolute;
  left: 4px;
  width: 20px;
  height: 2px;
  border-radius: 999px;
  background: rgba(var(--ui-accent-rgb), 0.34);
  transition: background 120ms ease;
}

.navigator-bar.user {
  background: rgba(var(--ui-accent-rgb), 0.22);
}

.navigator-bar.visible {
  background: var(--ui-accent);
}

.navigator-progress {
  width: 8px;
  flex: 0 0 auto;
  padding: 16px 0;
  pointer-events: auto;
}

.navigator-track {
  position: relative;
  width: 100%;
  height: 100%;
  border-radius: 999px;
  background: rgba(var(--ui-text-rgb), 0.05);
  cursor: pointer;
}

.navigator-thumb {
  position: absolute;
  right: 0;
  left: 0;
  border-radius: 999px;
  background: rgba(var(--ui-accent-rgb), 0.5);
  cursor: grab;
  transition: background 120ms ease;
}

.navigator-thumb:hover,
.navigator-thumb.dragging {
  background: var(--ui-accent);
}

.navigator-thumb.dragging {
  cursor: grabbing;
}

@keyframes navigator-in {
  from {
    opacity: 0;
    transform: scale(0.96);
  }

  to {
    opacity: 1;
    transform: scale(1);
  }
}

@keyframes navigator-out {
  from {
    opacity: 1;
    transform: scale(1);
  }

  to {
    opacity: 0;
    transform: scale(0.96);
  }
}

.message-navigator {
  right: auto;
  left: 2px;
}
.navigator-panel {
  transform-origin: top left;
  margin-left: 15px;
  margin-right: 0;
  background: var(--ui-elevated);
}
.navigator-progress {
  width: 10px;
}
.navigator-track {
  border-radius: 0;
  background: repeating-linear-gradient(to bottom, transparent 0 9px, var(--ui-border) 9px 10px);
}
.navigator-thumb {
  background: var(--ui-subtle);
  border-radius: 2px;
}
</style>
