<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { boundedSize } from '../../lib/interfacePreferences'

const props = withDefaults(
  defineProps<{
    modelValue: number
    min: number
    max: number
    defaultValue: number
    label: string
    axis?: 'horizontal' | 'vertical'
    reverse?: boolean
  }>(),
  { axis: 'horizontal', reverse: false }
)
const emit = defineEmits<{ 'update:modelValue': [value: number] }>()
const dragging = ref(false)
let origin = 0
let initial = 0
let savedCursor = ''
let savedSelection = ''

function update(value: number): void {
  emit('update:modelValue', boundedSize(value, props.min, props.max))
}
function begin(event: PointerEvent): void {
  if (event.button !== 0) return
  event.preventDefault()
  ;(event.currentTarget as HTMLElement).focus()
  initial = props.modelValue
  origin = props.axis === 'horizontal' ? event.clientX : event.clientY
  savedCursor = document.body.style.cursor
  savedSelection = document.body.style.userSelect
  document.body.style.cursor = props.axis === 'horizontal' ? 'col-resize' : 'row-resize'
  document.body.style.userSelect = 'none'
  dragging.value = true
  ;(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId)
}
function move(event: PointerEvent): void {
  if (!dragging.value) return
  const current = props.axis === 'horizontal' ? event.clientX : event.clientY
  update(initial + (current - origin) * (props.reverse ? -1 : 1))
}
function end(): void {
  if (!dragging.value) return
  dragging.value = false
  document.body.style.cursor = savedCursor
  document.body.style.userSelect = savedSelection
}
function keyboard(event: KeyboardEvent): void {
  const keys = props.axis === 'horizontal' ? ['ArrowLeft', 'ArrowRight'] : ['ArrowUp', 'ArrowDown']
  if (event.key === 'Home') update(props.min)
  else if (event.key === 'End') update(props.max)
  else if (keys.includes(event.key)) {
    const direction = event.key === keys[0] ? -1 : 1
    update(props.modelValue + direction * (props.reverse ? -1 : 1) * (event.shiftKey ? 32 : 8))
  } else return
  event.preventDefault()
}
onBeforeUnmount(end)
</script>

<template>
  <div
    class="resize-handle"
    :class="[axis, { dragging }]"
    role="separator"
    tabindex="0"
    :aria-label="label"
    :aria-orientation="axis === 'horizontal' ? 'vertical' : 'horizontal'"
    :aria-valuenow="modelValue"
    :aria-valuemin="min"
    :aria-valuemax="max"
    @pointerdown="begin"
    @pointermove="move"
    @pointerup="end"
    @pointercancel="end"
    @lostpointercapture="end"
    @keydown="keyboard"
    @dblclick="update(defaultValue)"
  />
</template>

<style scoped>
.resize-handle {
  position: relative;
  flex: 0 0 6px;
  z-index: 3;
  touch-action: none;
  outline-offset: -2px;
}
.horizontal {
  width: 6px;
  cursor: col-resize;
}
.vertical {
  height: 6px;
  width: 100%;
  cursor: row-resize;
}
.resize-handle::after {
  content: '';
  position: absolute;
  inset: 0 2px;
  background: var(--ui-border);
}
.vertical::after {
  inset: 2px 0;
}
.resize-handle:hover::after,
.resize-handle:focus-visible::after,
.dragging::after {
  background: var(--ui-accent);
}
</style>
