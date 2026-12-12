<script setup lang="ts">
import { onBeforeUnmount, ref } from 'vue'
import { boundedSize } from '../../lib/interfacePreferences'
import { isPrimaryPress, trackPointer } from '../../lib/pointerGesture'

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
const SNAP_IN = 4
const SNAP_OUT = 10
const pressed = ref(false)
const dragging = ref(false)
const snapped = ref(false)
let cancelGesture: (() => void) | undefined

function update(value: number): void {
  emit('update:modelValue', boundedSize(value, props.min, props.max))
}

function begin(event: PointerEvent): void {
  if (!isPrimaryPress(event) || pressed.value) return
  event.preventDefault()
  const handle = event.currentTarget as HTMLElement
  handle.focus({ preventScroll: true })
  const initial = props.modelValue
  const origin = Math.min(props.max, Math.max(props.min, initial))
  const direction = props.reverse ? -1 : 1
  const style = document.body.style
  const { cursor, userSelect } = style
  let applied = initial
  let pending = initial
  let frame: number | undefined
  let atDefault = origin === props.defaultValue

  function flush(): void {
    frame = undefined
    snapped.value = atDefault
    if (pending === applied) return
    applied = pending
    emit('update:modelValue', applied)
  }

  pressed.value = true
  style.cursor = props.axis === 'horizontal' ? 'col-resize' : 'row-resize'
  style.userSelect = 'none'
  cancelGesture = trackPointer(event, {
    axis: props.axis,
    threshold: 3,
    capture: 'press',
    move(distance) {
      dragging.value = true
      const raw = origin + direction * distance
      const preset = props.defaultValue
      atDefault =
        preset >= props.min &&
        preset <= props.max &&
        Math.abs(raw - preset) <= (atDefault ? SNAP_OUT : SNAP_IN)
      pending = boundedSize(atDefault ? preset : raw, props.min, props.max)
      if (frame === undefined) frame = requestAnimationFrame(flush)
    },
    finish(result) {
      if (frame !== undefined) cancelAnimationFrame(frame)
      if (result === 'drag') flush()
      else if (applied !== initial) emit('update:modelValue', initial)
      pressed.value = false
      dragging.value = false
      snapped.value = false
      style.cursor = cursor
      style.userSelect = userSelect
      cancelGesture = undefined
    }
  })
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

onBeforeUnmount(() => cancelGesture?.())
</script>

<template>
  <div
    class="resize-handle"
    :class="[axis, { pressed, dragging, snapped }]"
    role="separator"
    tabindex="0"
    :aria-label="label"
    :aria-orientation="axis === 'horizontal' ? 'vertical' : 'horizontal'"
    :aria-valuenow="modelValue"
    :aria-valuemin="min"
    :aria-valuemax="max"
    @pointerdown="begin"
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
.resize-handle.pressed::after {
  background: var(--ui-accent);
}
.pressed::after {
  box-shadow: 0 0 0 1px rgba(var(--ui-accent-rgb), 0.4);
}
.resize-handle.snapped::after {
  background: var(--ui-info);
  box-shadow: 0 0 0 1px var(--ui-info);
}
</style>
