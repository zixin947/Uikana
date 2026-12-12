<script setup lang="ts">
import { ArrowDown, ArrowUp } from '@lucide/vue'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import type { ChatMessage } from '../../stores/chat'
import { parseMessageContext } from '../../lib/composerContext'
const props = defineProps<{ messages: ChatMessage[]; scrollContainer: HTMLElement | null }>()
const hoveredId = ref('')
const currentId = ref('')
const scrollable = ref(false)
const tickLimit = ref(30)
const turns = computed(() => props.messages.filter((message) => message.role === 'user'))
function preview(message: ChatMessage): string {
  const context = parseMessageContext(message.content)
  return (
    context.text.replace(/\s+/g, ' ').trim() ||
    context.snapshots.map((file) => file.name).join('、') ||
    '文件引用'
  )
}
const sample = computed(() =>
  turns.value.length <= tickLimit.value
    ? turns.value
    : Array.from(
        { length: tickLimit.value },
        (_, index) =>
          turns.value[Math.round((index * (turns.value.length - 1)) / (tickLimit.value - 1))]
      )
)
const ticks = computed(() =>
  sample.value.map((message) => ({ id: message.id, preview: preview(message) }))
)
let hoverTimer: number | undefined
function showPreview(id: string, delay = false): void {
  window.clearTimeout(hoverTimer)
  if (!delay) hoveredId.value = id
  else hoverTimer = window.setTimeout(() => (hoveredId.value = id), 120)
}
let observer: ResizeObserver | null = null
let bound: HTMLElement | null = null
let frame = 0
function measure(): void {
  const container = props.scrollContainer
  frame = 0
  if (!container?.clientHeight) return
  tickLimit.value = Math.max(3, Math.min(40, Math.floor((container.clientHeight - 48) / 8)))
  scrollable.value = container.scrollHeight > container.clientHeight + 20
  const boundary = container.getBoundingClientRect().top + container.clientHeight / 3
  const rows = ticks.value
  let low = 0,
    high = rows.length
  while (low < high) {
    const mid = (low + high) >>> 1
    const row = container.querySelector<HTMLElement>(
      '[data-message-id="' + CSS.escape(rows[mid].id) + '"]'
    )
    if (row && row.getBoundingClientRect().top <= boundary) low = mid + 1
    else high = mid
  }
  currentId.value = rows[Math.max(0, low - 1)]?.id ?? ''
}
function schedule(): void {
  if (!frame) frame = requestAnimationFrame(measure)
}
function scroll(id: string, smooth = true): void {
  const container = props.scrollContainer
  const node = container?.querySelector<HTMLElement>('[data-message-id="' + CSS.escape(id) + '"]')
  if (!node || !container) return
  container.scrollTo({
    top:
      container.scrollTop +
      node.getBoundingClientRect().top -
      container.getBoundingClientRect().top -
      20,
    behavior:
      smooth && !matchMedia('(prefers-reduced-motion: reduce)').matches ? 'smooth' : 'instant'
  })
}
function edge(bottom: boolean): void {
  props.scrollContainer?.scrollTo({
    top: bottom ? props.scrollContainer.scrollHeight : 0,
    behavior:
      props.messages.length > 32 || matchMedia('(prefers-reduced-motion: reduce)').matches
        ? 'instant'
        : 'smooth'
  })
}
watch(
  () => props.scrollContainer,
  async (container) => {
    bound?.removeEventListener('scroll', schedule)
    observer?.disconnect()
    bound = container
    container?.addEventListener('scroll', schedule, { passive: true })
    await nextTick()
    if (container && bound === container) {
      observer = new ResizeObserver(schedule)
      observer.observe(container)
      if (container.firstElementChild) observer.observe(container.firstElementChild)
    }
    schedule()
  },
  { immediate: true }
)
watch(
  [() => props.messages, () => props.messages.length, () => props.messages.at(-1)?.content],
  schedule,
  { flush: 'post' }
)
onBeforeUnmount(() => {
  window.clearTimeout(hoverTimer)
  bound?.removeEventListener('scroll', schedule)
  observer?.disconnect()
  cancelAnimationFrame(frame)
})
</script>
<template>
  <nav v-if="scrollable && turns.length" class="message-ruler" aria-label="消息轮次导航">
    <button class="edge" type="button" title="回到顶部" aria-label="回到顶部" @click="edge(false)">
      <ArrowUp :size="12" />
    </button>
    <button
      v-for="message in ticks"
      :key="message.id"
      class="tick"
      :class="{ active: currentId === message.id }"
      type="button"
      :aria-label="`定位消息：${message.preview.slice(0, 80)}`"
      @mouseenter="showPreview(message.id, true)"
      @mouseleave="showPreview('')"
      @focus="showPreview(message.id)"
      @blur="showPreview('')"
      @click="scroll(message.id)"
      @keydown.enter.prevent="scroll(message.id, false)"
    >
      <span class="bar" /><span v-if="hoveredId === message.id" class="tick-preview" role="tooltip"
        ><small>第 {{ turns.findIndex((item) => item.id === message.id) + 1 }} 轮</small
        >{{ message.preview.slice(0, 160) }}</span
      >
    </button>
    <button
      class="edge"
      type="button"
      title="跳到最新消息"
      aria-label="跳到最新消息"
      @click="edge(true)"
    >
      <ArrowDown :size="12" />
    </button>
  </nav>
</template>
<style scoped>
.message-ruler {
  position: absolute;
  left: 2px;
  top: 50%;
  transform: translateY(-50%);
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 20px;
  max-height: calc(100% - 16px);
  z-index: 20;
}
.message-ruler button {
  display: grid;
  flex-shrink: 1;
  place-items: center;
  width: 20px;
  border: 0;
  padding: 0;
  background: transparent;
  color: var(--ui-subtle);
  cursor: pointer;
}
.tick {
  position: relative;
  min-height: 5px;
  height: 10px;
}
.bar {
  height: 2px;
  width: 7px;
  background: var(--ui-border-strong, var(--ui-subtle));
  border-radius: 2px;
  opacity: 0.45;
}
.tick.active .bar,
.tick:hover .bar,
.tick:focus-visible .bar {
  width: 12px;
  opacity: 1;
  background: var(--ui-accent);
}
.edge {
  min-height: 22px;
  opacity: 0.3;
}
.message-ruler:hover .edge,
.edge:focus-visible {
  opacity: 1;
}
.tick-preview {
  position: absolute;
  left: 24px;
  top: 50%;
  transform: translateY(-50%);
  width: min(260px, 48vw);
  box-sizing: border-box;
  padding: 10px 12px;
  border: 1px solid var(--ui-border);
  background: var(--ui-elevated);
  color: var(--ui-text);
  border-radius: 9px;
  text-align: left;
  font-size: 11px;
  line-height: 1.5;
  box-shadow: var(--ui-shadow);
  overflow-wrap: anywhere;
  pointer-events: none;
}
.tick-preview small {
  display: block;
  color: var(--ui-subtle);
  margin-bottom: 4px;
}
</style>
