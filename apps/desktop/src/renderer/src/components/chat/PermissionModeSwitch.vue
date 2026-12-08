<script setup lang="ts">
import { Map as MapIcon, Zap } from '@lucide/vue'
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { permissionModes } from '../../lib/agentPermissionMode'
import type { ToolApprovalMode } from '../../stores/chat'

const props = defineProps<{ mode: ToolApprovalMode; disabled: boolean; pending: boolean }>()
const emit = defineEmits<{ change: [mode: ToolApprovalMode] }>()
const modes = ['auto', 'plan'] as const
const group = ref<HTMLElement | null>(null)
const thumb = ref<HTMLElement | null>(null)
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
let stretch: Animation | undefined

watch(
  () => props.mode,
  () => {
    stretch?.cancel()
    if (reducedMotion.matches || !thumb.value) return
    stretch = thumb.value.animate(
      [
        { transform: 'scaleX(1)' },
        { transform: 'scaleX(1.22)', offset: 0.38 },
        { transform: 'scaleX(0.96)', offset: 0.77 },
        { transform: 'scaleX(1)' }
      ],
      { duration: 230, easing: 'cubic-bezier(0.23, 1, 0.32, 1)' }
    )
  },
  { flush: 'post' }
)

function updateMotion(): void {
  if (reducedMotion.matches) stretch?.cancel()
}
onMounted(() => reducedMotion.addEventListener('change', updateMotion))
onBeforeUnmount(() => {
  reducedMotion.removeEventListener('change', updateMotion)
  stretch?.cancel()
})

function choose(mode: ToolApprovalMode): void {
  if (props.disabled || props.pending || props.mode === mode) return
  emit('change', mode)
}

function handleKey(event: KeyboardEvent): void {
  if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return
  let mode: ToolApprovalMode
  switch (event.key) {
    case 'ArrowLeft':
    case 'ArrowRight':
    case 'ArrowUp':
    case 'ArrowDown':
      mode = props.mode === 'auto' ? 'plan' : 'auto'
      break
    case 'Home':
      mode = 'auto'
      break
    case 'End':
      mode = 'plan'
      break
    default:
      return
  }
  event.preventDefault()
  if (props.disabled || props.pending) return
  choose(mode)
  void nextTick(() => group.value?.querySelector<HTMLElement>(`button[value="${mode}"]`)?.focus())
}
</script>

<template>
  <div
    ref="group"
    class="permission-switch"
    role="radiogroup"
    aria-label="权限模式"
    :aria-disabled="disabled || pending"
    :data-mode="mode"
    @keydown="handleKey"
  >
    <span class="permission-indicator" aria-hidden="true">
      <span ref="thumb" class="permission-thumb" />
    </span>
    <button
      v-for="choice in modes"
      :key="choice"
      type="button"
      role="radio"
      :value="choice"
      :tabindex="mode === choice ? 0 : -1"
      :aria-checked="mode === choice"
      :aria-label="permissionModes[choice].label"
      :title="permissionModes[choice].description"
      :disabled="disabled"
      @click="choose(choice)"
    >
      <Zap v-if="choice === 'auto'" :size="12" aria-hidden="true" />
      <MapIcon v-else :size="12" aria-hidden="true" />
      <span>{{ choice === 'auto' ? '完全自动' : '计划' }}</span>
    </button>
  </div>
</template>

<style scoped>
.permission-switch {
  position: relative;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  flex: 0 0 auto;
  min-height: 29px;
  padding: 2px;
  border-radius: 8px;
  background: var(--ui-code);
  overflow: hidden;
}
.permission-switch[aria-disabled='true'] {
  opacity: 0.65;
}
.permission-indicator {
  position: absolute;
  inset: 2px auto 2px 2px;
  width: calc(50% - 2px);
  pointer-events: none;
  transition: transform 230ms cubic-bezier(0.23, 1, 0.32, 1);
}
.permission-switch[data-mode='plan'] .permission-indicator {
  transform: translateX(100%);
}
.permission-thumb {
  display: block;
  height: 100%;
  border-radius: 6px;
  background: var(--ui-hover);
  box-shadow: inset 0 0 0 1px var(--ui-border);
}
.permission-switch button {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-height: 25px;
  padding: 0 6px;
  color: var(--ui-muted);
  border: 0;
  border-radius: 6px;
  background: transparent;
  font: inherit;
  font-size: 11px;
  white-space: nowrap;
  cursor: pointer;
}
.permission-switch button[aria-checked='true'],
.permission-switch button:not(:disabled):hover {
  color: var(--ui-text);
}
.permission-switch button:focus-visible {
  outline: 2px solid var(--ui-info);
  outline-offset: -2px;
}
@container (max-width: 360px) {
  .permission-switch button {
    padding-inline: 4px;
  }
  .permission-switch button svg {
    display: none;
  }
}
@media (prefers-reduced-motion: reduce) {
  .permission-indicator {
    transition: none;
  }
}
</style>
