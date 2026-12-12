<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { isPrimaryPress, trackPointer } from '../../lib/pointerGesture'
import { springMotion } from '../../lib/springMotion'

const props = defineProps<{ duration: number; busy?: boolean }>()
const emit = defineEmits<{ dismiss: [] }>()
const DISMISS_DISTANCE = 44
const EXIT_OFFSET = 120
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
const hidden = ref(document.hidden)
const counting = computed(() => props.duration > 0)
const root = ref<HTMLElement | null>(null)
const hovering = ref(false)
const focused = ref(false)
const held = ref(false)
const dragging = ref(false)
type NoticeMotion = 'idle' | 'returning' | 'closing' | 'dismissed'
const motion = ref<NoticeMotion>('idle')
const offset = ref(0)
const opacity = computed(() =>
  Math.min(1, Math.max(0, (EXIT_OFFSET - offset.value) / (EXIT_OFFSET - DISMISS_DISTANCE)))
)
const paused = computed(
  () =>
    hidden.value ||
    hovering.value ||
    focused.value ||
    held.value ||
    motion.value !== 'idle' ||
    props.busy
)
let cancelGesture: (() => void) | undefined
let stopSpring: (() => void) | undefined
let blockedClick: number | undefined
let remaining = props.duration
let deadline: number | undefined
let expiry: number | undefined

function pauseExpiry(): void {
  if (deadline !== undefined) remaining = Math.max(0, deadline - performance.now())
  deadline = undefined
  window.clearTimeout(expiry)
}

function interrupt(next: NoticeMotion): void {
  stopSpring?.()
  stopSpring = undefined
  motion.value = next
}

function finishMotion(): void {
  const closing = motion.value === 'closing'
  interrupt(closing ? 'dismissed' : 'idle')
  offset.value = closing ? EXIT_OFFSET : 0
  if (closing) emit('dismiss')
}

function settle(close: boolean, velocity: number): void {
  interrupt(close ? 'closing' : 'returning')
  const target = close ? EXIT_OFFSET : 0
  if (reducedMotion.matches || hidden.value || (offset.value === target && velocity === 0))
    return finishMotion()
  stopSpring = springMotion({
    from: offset.value,
    to: target,
    velocity,
    update(value) {
      offset.value = Math.min(EXIT_OFFSET, value)
    },
    complete: finishMotion
  })
}

watch(
  paused,
  (value) => {
    pauseExpiry()
    if (!counting.value || value) return
    deadline = performance.now() + remaining
    expiry = window.setTimeout(() => settle(true, 0), remaining)
  },
  { immediate: true }
)

function elasticOffset(origin: number, distance: number): number {
  const value = origin + distance
  if (value < 0) return value / (2 - value / 16)
  const edge = Math.max(DISMISS_DISTANCE, origin)
  if (value <= edge) return value
  if (edge >= EXIT_OFFSET) return EXIT_OFFSET
  const extra = value - edge
  return edge + extra / (1 + extra / (EXIT_OFFSET - edge))
}

function start(event: PointerEvent): void {
  if (!isPrimaryPress(event) || held.value) return
  blockedClick = undefined
  if (!counting.value || props.busy) return
  if (event.target instanceof Element && event.target.closest('[data-notice-action]')) {
    if (motion.value === 'closing') settle(false, 0)
    return
  }

  event.preventDefault()
  interrupt('idle')
  held.value = true
  const origin = offset.value
  let lastTime = event.timeStamp
  let velocity = 0
  let dismiss = false
  cancelGesture = trackPointer(event, {
    axis: 'down',
    threshold: 5,
    capture: 'drag',
    move(distance, time) {
      dragging.value = true
      const next = elasticOffset(origin, distance)
      const elapsed = Math.max(1, time - lastTime)
      if (next !== offset.value) {
        velocity = Math.max(-1.5, Math.min(1.5, (next - offset.value) / elapsed))
        lastTime = time
        offset.value = next
      } else if (elapsed >= 80) velocity = 0
      const average = distance / Math.max(1, time - event.timeStamp)
      dismiss = distance >= DISMISS_DISTANCE || (distance >= 20 && average > 0.4 && velocity >= 0)
    },
    finish(result) {
      if (result !== 'tap') blockedClick = event.pointerId
      cancelGesture = undefined
      held.value = false
      dragging.value = false
      settle(result === 'drag' && dismiss, result === 'drag' ? velocity : 0)
    }
  })
}

function guardClick(event: MouseEvent): void {
  if (blockedClick === undefined || event.detail === 0) return
  if (event instanceof PointerEvent && event.pointerId !== blockedClick) return
  blockedClick = undefined
  event.preventDefault()
  event.stopPropagation()
}

function focusOut(event: FocusEvent): void {
  focused.value =
    event.relatedTarget instanceof Node && root.value?.contains(event.relatedTarget) === true
}

function updateMotion(): void {
  hidden.value = document.hidden
  if (hidden.value) hovering.value = false
  if (stopSpring && (hidden.value || reducedMotion.matches)) finishMotion()
}

watch(
  () => props.busy,
  (busy) => {
    if (!busy || motion.value === 'dismissed') return
    cancelGesture?.()
    interrupt('idle')
    offset.value = 0
  }
)
onMounted(() => {
  reducedMotion.addEventListener('change', updateMotion)
  document.addEventListener('visibilitychange', updateMotion)
})
onBeforeUnmount(() => {
  reducedMotion.removeEventListener('change', updateMotion)
  document.removeEventListener('visibilitychange', updateMotion)
  cancelGesture?.()
  interrupt('idle')
  pauseExpiry()
})
</script>

<template>
  <article
    v-show="motion !== 'dismissed'"
    ref="root"
    class="swipe-notice"
    :class="{ dragging, closing: motion === 'closing' }"
    :data-counting="counting"
    :style="{
      '--notice-offset': `${offset}px`,
      '--notice-opacity': opacity,
      '--notice-duration': `${duration}ms`
    }"
    @pointerenter="hovering = true"
    @pointerleave="hovering = false"
    @pointerdown="start"
    @click.capture="guardClick"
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
  opacity: var(--notice-opacity);
}
.swipe-notice.dragging {
  user-select: none;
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
    opacity: 1;
  }
  .notice-fuse {
    animation: none;
  }
}
</style>
