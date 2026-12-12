<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ confirm: [] }>()
const HOLD_MS = 1000
const button = ref<HTMLButtonElement | null>(null)
const holding = ref(false)
type Press = { kind: 'pointer'; id: number; x: number; y: number } | { kind: 'key'; key: string }
let press: Press | undefined
let timer: number | undefined

function cancel(): void {
  const previous = press
  press = undefined
  holding.value = false
  window.removeEventListener('keydown', cancelOnEscape, true)
  window.clearTimeout(timer)
  timer = undefined
  if (previous?.kind === 'pointer' && button.value?.hasPointerCapture(previous.id))
    button.value.releasePointerCapture(previous.id)
}

function cancelOnEscape(event: KeyboardEvent): void {
  if (event.key === 'Escape') cancel()
}

function stillPressed(active: Press): boolean {
  const target = button.value
  if (!target?.isConnected || target.disabled || document.hidden || !document.hasFocus())
    return false
  if (active.kind === 'key') return document.activeElement === target
  return (
    target.hasPointerCapture(active.id) &&
    target.contains(document.elementFromPoint(active.x, active.y))
  )
}

function start(next: Press): void {
  if (props.disabled || press) return
  press = next
  holding.value = true
  window.addEventListener('keydown', cancelOnEscape, true)
  timer = window.setTimeout(() => {
    if (press !== next) return
    const confirm = !props.disabled && stillPressed(next)
    cancel()
    if (confirm) emit('confirm')
  }, HOLD_MS)
}

function pointerDown(event: PointerEvent): void {
  if (props.disabled || press || event.button !== 0 || !event.isPrimary || event.ctrlKey) return
  button.value?.setPointerCapture(event.pointerId)
  start({ kind: 'pointer', id: event.pointerId, x: event.clientX, y: event.clientY })
}

function pointerMove(event: PointerEvent): void {
  if (press?.kind !== 'pointer' || press.id !== event.pointerId) return
  press.x = event.clientX
  press.y = event.clientY
  if (event.buttons !== 1 || !stillPressed(press)) cancel()
}

function pointerEnd(event: PointerEvent): void {
  if (press?.kind === 'pointer' && press.id === event.pointerId) cancel()
}

function keyDown(event: KeyboardEvent): void {
  if (event.key !== ' ' && event.key !== 'Enter') return
  if (event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  if (event.metaKey || event.ctrlKey || event.altKey || event.repeat) return
  start({ kind: 'key', key: event.key })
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
    title="按住约 1 秒确认，松开或按 Esc 取消。键盘可按住空格或回车"
    aria-keyshortcuts="Space Enter"
    @blur="cancel"
    @contextmenu="cancel"
    @dragstart="cancel"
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
}
.hold-confirm:focus-visible {
  outline: 2px solid var(--ui-accent);
  outline-offset: 2px;
}
.hold-confirm:disabled {
  opacity: 0.5;
  cursor: default;
}
.hold-fill {
  position: absolute;
  z-index: -1;
  inset: 0;
  background: rgba(var(--ui-danger-rgb), 0.18);
  transform: translateY(100%);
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
@media (any-pointer: coarse) {
  .hold-confirm {
    min-width: 44px;
    min-height: 44px;
  }
}
@media (prefers-reduced-motion: reduce) {
  .hold-confirm.holding {
    background: var(--ui-hover);
    box-shadow: inset 0 0 0 2px currentColor;
  }
  .holding .hold-fill {
    display: none;
    transition: none;
  }
}
</style>
