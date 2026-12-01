<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { floatingPosition } from '../../lib/floatingPosition'

const props = withDefaults(
  defineProps<{ open: boolean; anchor: HTMLElement | null; width?: number }>(),
  { width: 340 }
)
const panel = ref<HTMLElement | null>(null)
const position = ref({ left: '12px', top: '12px', width: '340px', maxHeight: '400px' })
let observer: ResizeObserver | null = null
let scheduled = 0
function measure(): void {
  if (!props.open || !props.anchor || !panel.value) return
  const rect = props.anchor.getBoundingClientRect()
  const result = floatingPosition(
    rect,
    { width: window.innerWidth, height: window.innerHeight },
    props.width,
    panel.value.scrollHeight
  )
  position.value = {
    left: `${result.left}px`,
    top: `${result.top}px`,
    width: `${result.width}px`,
    maxHeight: `${result.maxHeight}px`
  }
}
function schedule(): void {
  cancelAnimationFrame(scheduled)
  scheduled = requestAnimationFrame(measure)
}
function release(): void {
  observer?.disconnect()
  observer = null
  cancelAnimationFrame(scheduled)
  window.removeEventListener('resize', schedule)
  window.removeEventListener('scroll', schedule, true)
}
watch(
  () => props.open,
  async (open) => {
    release()
    if (!open) return
    await nextTick()
    if (!props.open) return
    measure()
    observer = new ResizeObserver(schedule)
    if (panel.value) observer.observe(panel.value)
    window.addEventListener('resize', schedule)
    window.addEventListener('scroll', schedule, true)
  },
  { immediate: true }
)
onBeforeUnmount(release)
</script>

<template>
  <Teleport to="body">
    <div v-if="open" ref="panel" class="floating-panel" data-composer-overlay :style="position">
      <slot />
    </div>
  </Teleport>
</template>

<style scoped>
.floating-panel {
  position: fixed;
  z-index: 180;
  overflow: auto;
  overscroll-behavior: contain;
  background: var(--ui-elevated);
  color: var(--ui-text);
  border: 1px solid var(--ui-border);
  border-radius: 12px;
  box-shadow: var(--ui-shadow);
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
