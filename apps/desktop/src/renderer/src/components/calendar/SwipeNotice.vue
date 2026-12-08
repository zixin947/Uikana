<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps<{ duration: number; busy?: boolean }>()
const emit = defineEmits<{ dismiss: [] }>()
const counting = computed(() => props.duration > 0)
const root = ref<HTMLElement | null>(null)
const hovering = ref(false)
const focused = ref(false)
const held = ref(false)
const dragging = ref(false)
const closing = ref(false)
const offset = ref(0)
const paused = computed(
  () => hovering.value || focused.value || held.value || closing.value || props.busy
)
let pointer: { id: number; y: number; timestamp: number } | undefined
let remaining = props.duration
let deadline: number | undefined
let expiry: number | undefined
let exitTimer: number | undefined

function pauseExpiry(): void {
  if (deadline !== undefined) remaining = Math.max(0, deadline - performance.now())
  deadline = undefined
  window.clearTimeout(expiry)
}

function dismiss(): void {
  if (closing.value) return
  closing.value = true
  pauseExpiry()
  exitTimer = window.setTimeout(() => emit('dismiss'), 180)
}

watch(
  paused,
  (value) => {
    pauseExpiry()
    if (!counting.value || value) return
    deadline = performance.now() + remaining
    expiry = window.setTimeout(dismiss, remaining)
  },
  { immediate: true }
)

function start(event: PointerEvent): void {
  if (
    !counting.value ||
    props.busy ||
    closing.value ||
    pointer ||
    event.button !== 0 ||
    !event.isPrimary
  )
    return
  if (event.target instanceof Element && event.target.closest('[data-notice-action]')) return
  pointer = { id: event.pointerId, y: event.clientY, timestamp: event.timeStamp }
  held.value = true
}

function move(event: PointerEvent): void {
  if (!pointer || pointer.id !== event.pointerId) return
  const distance = event.clientY - pointer.y
  if (!dragging.value && distance < 5) return
  if (!dragging.value) {
    dragging.value = true
    root.value?.setPointerCapture(event.pointerId)
  }
  offset.value = Math.max(0, Math.min(distance, 120))
}

function end(event: PointerEvent): void {
  if (!pointer || pointer.id !== event.pointerId) return
  const dragged = dragging.value && event.type === 'pointerup'
  const distance = event.clientY - pointer.y
  const elapsed = Math.max(1, event.timeStamp - pointer.timestamp)
  pointer = undefined
  held.value = false
  dragging.value = false
  offset.value = 0
  if (root.value?.hasPointerCapture(event.pointerId))
    root.value.releasePointerCapture(event.pointerId)
  if (dragged && (distance >= 44 || (distance >= 20 && distance / elapsed > 0.4))) dismiss()
}

function leave(event: PointerEvent): void {
  hovering.value = false
  if (!dragging.value) end(event)
}

function focusOut(event: FocusEvent): void {
  focused.value =
    event.relatedTarget instanceof Node && root.value?.contains(event.relatedTarget) === true
}

onBeforeUnmount(() => {
  pauseExpiry()
  window.clearTimeout(exitTimer)
})
</script>

<template>
  <article
    ref="root"
    class="swipe-notice"
    :class="{ dragging, closing }"
    :data-counting="counting"
    :style="{ '--notice-offset': `${offset}px`, '--notice-duration': `${duration}ms` }"
    @pointerenter="hovering = true"
    @pointerleave="leave"
    @pointerdown="start"
    @pointermove="move"
    @pointerup="end"
    @pointercancel="end"
    @lostpointercapture="end"
    @focusin="focused = true"
    @focusout="focusOut"
  >
    <slot />
    <i v-if="counting" class="notice-fuse" :class="{ paused }" aria-hidden="true" />
  </article>
</template>

<style scoped>
.swipe-notice {
  position: relative;
  overflow: hidden;
}
.swipe-notice[data-counting='true'] {
  touch-action: pan-x;
  transform: translateY(var(--notice-offset));
  transition:
    opacity 180ms cubic-bezier(0.23, 1, 0.32, 1),
    transform 180ms cubic-bezier(0.23, 1, 0.32, 1);
}
.swipe-notice.dragging {
  transition: none;
  user-select: none;
}
.swipe-notice.closing {
  opacity: 0;
  transform: translateY(100%);
  pointer-events: none;
}
.notice-fuse {
  position: absolute;
  inset: auto 0 0;
  height: 2px;
  background: var(--ui-info);
  transform-origin: left;
  animation: notice-expiry var(--notice-duration) linear both;
  pointer-events: none;
}
.notice-fuse.paused {
  animation-play-state: paused;
}
@keyframes notice-expiry {
  to {
    transform: scaleX(0);
  }
}
@media (prefers-reduced-motion: reduce) {
  .swipe-notice[data-counting='true'] {
    transform: none;
    transition-property: opacity;
  }
  .notice-fuse {
    animation: none;
  }
}
</style>
