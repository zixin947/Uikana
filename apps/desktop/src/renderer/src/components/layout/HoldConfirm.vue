<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ confirm: [] }>()
const HOLD_MS = 1000
const button = ref<HTMLButtonElement | null>(null)
const holding = ref(false)
type Press = { kind: 'pointer'; id: number } | { kind: 'key'; key: string }
let press: Press | undefined
let timer: number | undefined

function cancel(): void {
  const previous = press
  press = undefined
  holding.value = false
  window.clearTimeout(timer)
  timer = undefined
  if (previous?.kind === 'pointer' && button.value?.hasPointerCapture(previous.id))
    button.value.releasePointerCapture(previous.id)
}

function start(next: Press): void {
  if (props.disabled || press) return
  press = next
  holding.value = true
  timer = window.setTimeout(() => {
    const confirm = Boolean(press && !props.disabled && !document.hidden && document.hasFocus())
    cancel()
    if (confirm) emit('confirm')
  }, HOLD_MS)
}

function pointerDown(event: PointerEvent): void {
  if (props.disabled || press || event.button !== 0 || !event.isPrimary) return
  button.value?.setPointerCapture(event.pointerId)
  start({ kind: 'pointer', id: event.pointerId })
}

function pointerMove(event: PointerEvent): void {
  if (press?.kind !== 'pointer' || press.id !== event.pointerId || !button.value) return
  const rect = button.value.getBoundingClientRect()
  if (
    event.clientX < rect.left ||
    event.clientX > rect.right ||
    event.clientY < rect.top ||
    event.clientY > rect.bottom
  )
    cancel()
}

function pointerEnd(event: PointerEvent): void {
  if (press?.kind === 'pointer' && press.id === event.pointerId) cancel()
}

function keyDown(event: KeyboardEvent): void {
  if (event.key !== ' ' && event.key !== 'Enter') return
  if (event.isComposing || event.metaKey || event.ctrlKey || event.altKey) return
  event.preventDefault()
  if (!event.repeat) start({ kind: 'key', key: event.key })
}

function keyUp(event: KeyboardEvent): void {
  if (event.key !== ' ' && event.key !== 'Enter') return
  event.preventDefault()
  if (press?.kind === 'key' && press.key === event.key) cancel()
}

function accessibleClick(event: MouseEvent): void {
  // 读屏的虚拟点击仍可在已有的二次确认中操作。
  if (event instanceof PointerEvent && event.pointerType) return
  if (event.isTrusted && event.detail === 0 && !press && !props.disabled) emit('confirm')
}

function visibilityChanged(): void {
  if (document.hidden) cancel()
}

watch(
  () => props.disabled,
  (disabled) => {
    if (disabled) cancel()
  }
)
onMounted(() => {
  window.addEventListener('blur', cancel)
  document.addEventListener('visibilitychange', visibilityChanged)
})
onBeforeUnmount(() => {
  cancel()
  window.removeEventListener('blur', cancel)
  document.removeEventListener('visibilitychange', visibilityChanged)
})
</script>

<template>
  <button
    ref="button"
    type="button"
    class="hold-confirm"
    :class="{ holding }"
    :disabled="disabled"
    :style="{ '--hold-duration': `${HOLD_MS}ms` }"
    title="按住约 1 秒，键盘可按住空格或回车"
    aria-keyshortcuts="Space Enter"
    @blur="cancel"
    @pointerdown="pointerDown"
    @pointermove="pointerMove"
    @pointerup="pointerEnd"
    @pointercancel="pointerEnd"
    @lostpointercapture="pointerEnd"
    @keydown="keyDown"
    @keyup="keyUp"
    @click="accessibleClick"
  >
    <span class="hold-fill" aria-hidden="true" />
    <span class="hold-label"><slot /></span>
  </button>
</template>

<style scoped>
.hold-confirm {
  position: relative;
  isolation: isolate;
  padding: 6px 9px;
  border: 1px solid var(--ui-danger);
  border-radius: 6px;
  background: var(--ui-surface);
  color: var(--ui-danger);
  font: inherit;
  cursor: pointer;
  overflow: hidden;
  touch-action: none;
  user-select: none;
  transition: transform 160ms cubic-bezier(0.23, 1, 0.32, 1);
}
.hold-confirm:disabled {
  opacity: 0.5;
  cursor: default;
}
.hold-confirm.holding {
  transform: scale(0.985);
}
.hold-fill {
  position: absolute;
  z-index: -1;
  inset: 0;
  background: rgba(var(--ui-danger-rgb), 0.18);
  transform: translateY(100%);
  transition: transform 160ms cubic-bezier(0.23, 1, 0.32, 1);
  pointer-events: none;
}
.holding .hold-fill {
  transform: translateY(0);
  transition: transform var(--hold-duration) linear;
}
.hold-label {
  position: relative;
  pointer-events: none;
}
@media (prefers-reduced-motion: reduce) {
  .hold-confirm.holding {
    transform: none;
    background: var(--ui-hover);
  }
  .hold-fill {
    display: none;
  }
}
</style>
