<script setup lang="ts">
import { computed, inject, onBeforeUnmount, provide, ref, watch } from 'vue'
import { floatingPosition } from '../../lib/floatingPosition'

const props = withDefaults(
  defineProps<{
    open: boolean
    anchor: HTMLElement | null
    width?: number
    fromCorner?: boolean
  }>(),
  { width: 340 }
)
const panelLayer = 180
const depth = inject<number>('floating-panel-depth', 0)
provide('floating-panel-depth', depth + 1)
const panel = ref<HTMLElement | null>(null)
const visible = computed(() => props.open && !!props.anchor)
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')
let motion: { element: HTMLElement; animation: Animation } | undefined
let interrupted: { opacity: string; transform: string } | undefined

function measure(element: HTMLElement, anchor: HTMLElement): void {
  const rect = anchor.getBoundingClientRect()
  const hidden = !anchor.isConnected || (!rect.width && !rect.height)
  if (element.hidden !== hidden) element.hidden = hidden
  if (hidden) return
  const viewport = { width: window.innerWidth, height: window.innerHeight }
  const left = props.fromCorner ? rect.right - element.offsetWidth : rect.left
  const result = floatingPosition(
    { left, top: rect.top, bottom: rect.bottom },
    viewport,
    props.width,
    element.scrollHeight + element.offsetHeight - element.clientHeight
  )
  const side = result.top < rect.top ? 'above' : 'below'
  const originX = Math.max(0, Math.min(result.width, rect.right - result.left))
  if (element.dataset.side !== side) element.dataset.side = side
  const style = element.style
  const origin = `${originX}px ${side === 'above' ? 'bottom' : 'top'}`
  if (style.left !== `${result.left}px`) style.left = `${result.left}px`
  if (style.top !== `${result.top}px`) style.top = `${result.top}px`
  if (style.maxHeight !== `${result.maxHeight}px`) style.maxHeight = `${result.maxHeight}px`
  if (style.transformOrigin !== origin) style.transformOrigin = origin
}

function cancelMotion(): void {
  motion?.animation.cancel()
  motion = undefined
}

watch(visible, () => {
  if (!motion) return
  const { opacity, transform } = getComputedStyle(motion.element)
  interrupted = { opacity, transform }
  cancelMotion()
})

function animate(element: HTMLElement, entering: boolean, done?: () => void): void {
  const start = interrupted
  interrupted = undefined
  if (reduced.matches || element.hidden) return done?.()
  const style = getComputedStyle(element)
  const duration = parseFloat(
    style.getPropertyValue(entering ? '--motion-panel' : '--motion-quick')
  )
  if (!(duration > 0)) return done?.()
  const offset = element.dataset.side === 'above' ? 4 : -4
  const hidden = {
    opacity: 0,
    transform: `translateY(${offset}px) scale(${props.fromCorner ? 0.97 : 1})`
  }
  const shown = { opacity: 1, transform: 'none' }
  const animation = element.animate(
    [start ?? (entering ? hidden : shown), entering ? shown : hidden],
    { duration, easing: style.getPropertyValue('--motion-ease').trim() }
  )
  motion = { element, animation }
  const cancel = (): void => animation.cancel()
  reduced.addEventListener('change', cancel)
  const finish = (): void => {
    reduced.removeEventListener('change', cancel)
    if (motion?.animation === animation) motion = undefined
    done?.()
  }
  void animation.finished.then(finish, finish)
}

function returnFocus(element: HTMLElement): void {
  const anchor = props.anchor
  if (
    !anchor ||
    !element.contains(document.activeElement) ||
    document.querySelector('[aria-modal="true"]')
  )
    return
  const trigger = anchor.matches('button, textarea, input')
    ? anchor
    : anchor.querySelector('button')
  trigger?.focus({ preventScroll: true })
}

function leave(node: Element, done: () => void): void {
  const element = node as HTMLElement
  returnFocus(element)
  element.inert = true
  element.style.zIndex = String(panelLayer - 1)
  element.removeAttribute('data-composer-overlay')
  // 全局快捷键会查询菜单节点，退出中的菜单不能继续占用 Escape。
  element.querySelectorAll('[role="menu"]').forEach((menu) => menu.removeAttribute('role'))
  animate(element, false, done)
}

watch(
  [panel, () => props.anchor, () => props.width, () => props.fromCorner],
  ([element, anchor], [previous], onCleanup) => {
    if (!element || !anchor) return
    measure(element, anchor)
    if (element !== previous) animate(element, true)
    let frame = 0
    const schedule = (): void => {
      if (frame) return
      frame = requestAnimationFrame(() => {
        frame = 0
        measure(element, anchor)
      })
    }
    function onScroll(event: Event): void {
      const target = event.target
      if (target instanceof Node && target !== anchor && target.contains(anchor)) schedule()
    }
    const observer = new ResizeObserver(schedule)
    observer.observe(element)
    observer.observe(anchor)
    if (anchor.offsetParent) observer.observe(anchor.offsetParent)
    window.addEventListener('resize', schedule)
    window.addEventListener('scroll', onScroll, { capture: true, passive: true })
    onCleanup(() => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      window.removeEventListener('resize', schedule)
      window.removeEventListener('scroll', onScroll, true)
    })
  },
  { flush: 'post' }
)

onBeforeUnmount(() => {
  if (panel.value) returnFocus(panel.value)
  cancelMotion()
})
</script>

<template>
  <Teleport to="body">
    <Transition :css="false" @leave="leave">
      <div
        v-if="visible"
        ref="panel"
        class="floating-panel"
        data-composer-overlay
        :style="{ width: `${width}px`, zIndex: panelLayer + depth }"
      >
        <slot />
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.floating-panel {
  position: fixed;
  max-width: calc(100vw - 24px);
  overflow: auto;
  overscroll-behavior: contain;
  background: var(--ui-elevated);
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
  border-radius: 12px;
  box-shadow: var(--ui-shadow);
}
.floating-panel[inert] {
  pointer-events: none;
}
.floating-panel :deep(.context-popover),
.floating-panel :deep(.model-popover),
.floating-panel :deep(.effort-popover),
.floating-panel :deep(.skill-popover),
.floating-panel :deep(.collaboration-popover) {
  position: static !important;
  width: 100% !important;
  max-width: 100% !important;
  max-height: none !important;
  margin: 0 !important;
  border: 0 !important;
  box-shadow: none !important;
  transform: none !important;
}
</style>
