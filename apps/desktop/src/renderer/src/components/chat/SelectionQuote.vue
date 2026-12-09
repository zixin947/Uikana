<script setup lang="ts">
import { Quote } from '@lucide/vue'
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useChatStore } from '../../stores/chat'
import { useComposerDraftsStore } from '../../stores/composerDrafts'
import { useInterfaceStore } from '../../stores/interface'
import { maxQuoteChars, maxQuotes } from '../../lib/quotedSelection'
import type { QuoteSource } from '../../lib/quotedSelection'

// 在带 data-quote-source 的区域选中文字后，浮出“为 Agent 引用”。
const chat = useChatStore()
const drafts = useComposerDraftsStore()
const ui = useInterfaceStore()
const popover = ref<{ x: number; y: number; below: boolean } | null>(null)
let pending: { text: string; source: QuoteSource; label: string } | null = null
let frame = 0

function region(node: Node | null): HTMLElement | null {
  const element = node instanceof HTMLElement ? node : (node?.parentElement ?? null)
  return element?.closest<HTMLElement>('[data-quote-source]') ?? null
}

function hide(): void {
  popover.value = null
  pending = null
}

function inspect(): void {
  cancelAnimationFrame(frame)
  frame = requestAnimationFrame(() => {
    const selection = window.getSelection()
    const text = selection?.toString().trim() ?? ''
    if (!selection || selection.isCollapsed || !text || !selection.rangeCount) return hide()
    const area = region(selection.anchorNode)
    if (!area || area !== region(selection.focusNode)) return hide()
    const source = area.dataset.quoteSource === 'file' ? 'file' : 'message'
    const rect = selection.getRangeAt(0).getBoundingClientRect()
    if (!rect.width && !rect.height) return hide()
    pending = { text, source, label: area.dataset.quoteLabel || '' }
    const below = rect.top < 72
    const x = Math.min(Math.max(rect.left + rect.width / 2, 90), window.innerWidth - 90)
    popover.value = { x, y: below ? rect.bottom + 8 : rect.top - 8, below }
  })
}

function quote(): void {
  const conversationId = chat.activePersistedConversationId
  if (!pending || !conversationId) return hide()
  const draft = drafts.get(conversationId)
  if (pending.text.length > maxQuoteChars) {
    ui.notify('选中的内容太长，请缩小范围后再引用。')
    return hide()
  }
  if (draft.quotes.length >= maxQuotes) {
    ui.notify(`每条消息最多引用 ${maxQuotes} 段内容。`)
    return hide()
  }
  if (!draft.quotes.some((item) => item.text === pending?.text && item.label === pending.label))
    draft.quotes.push({ id: crypto.randomUUID(), ...pending })
  window.getSelection()?.removeAllRanges()
  hide()
  document.querySelector<HTMLTextAreaElement>('.composer-input textarea')?.focus()
}

function pointerDown(event: PointerEvent): void {
  if (!(event.target as HTMLElement | null)?.closest('.selection-quote')) hide()
}

function keyUp(event: KeyboardEvent): void {
  if (event.key === 'Escape') hide()
  else if (event.shiftKey || event.key === 'Shift') inspect()
}

onMounted(() => {
  document.addEventListener('mouseup', inspect)
  document.addEventListener('keyup', keyUp)
  document.addEventListener('pointerdown', pointerDown)
  window.addEventListener('scroll', hide, true)
  window.addEventListener('resize', hide)
})

onBeforeUnmount(() => {
  cancelAnimationFrame(frame)
  document.removeEventListener('mouseup', inspect)
  document.removeEventListener('keyup', keyUp)
  document.removeEventListener('pointerdown', pointerDown)
  window.removeEventListener('scroll', hide, true)
  window.removeEventListener('resize', hide)
})
</script>

<template>
  <Teleport to="body">
    <div
      v-if="popover"
      class="selection-quote"
      :class="{ below: popover.below }"
      :style="{ left: `${popover.x}px`, top: `${popover.y}px` }"
      @mousedown.prevent
    >
      <button type="button" @click="quote"><Quote :size="14" />为 Agent 引用</button>
    </div>
  </Teleport>
</template>

<style scoped>
.selection-quote {
  position: fixed;
  z-index: 90;
  transform: translate(-50%, -100%);
  padding: 4px;
  border: 1px solid var(--ui-border);
  border-radius: 10px;
  background: var(--ui-surface);
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
}

.selection-quote.below {
  transform: translate(-50%, 0);
}

.selection-quote button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 0;
  border-radius: 7px;
  padding: 6px 10px;
  background: transparent;
  color: var(--ui-text);
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}

.selection-quote button:hover {
  background: var(--ui-hover);
}

.selection-quote svg {
  color: var(--ui-accent);
}
</style>
