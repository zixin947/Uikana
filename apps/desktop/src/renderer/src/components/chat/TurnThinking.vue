<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import { Brain, ChevronRight } from '@lucide/vue'
import { formatDuration, type ThoughtTiming } from '../../lib/agentTurn'
import MarkdownRenderer from './MarkdownRenderer.vue'

const props = defineProps<{ text: string; active: boolean; timing?: ThoughtTiming }>()
const expanded = ref(false)
const bodyId = useId()
const now = ref(0)
let timer: number | undefined

watch(
  () => props.active,
  (active) => {
    expanded.value = active
    window.clearInterval(timer)
    timer = undefined
    if (active) {
      now.value = performance.now()
      timer = window.setInterval(() => (now.value = performance.now()), 250)
    }
  },
  { immediate: true }
)
onBeforeUnmount(() => window.clearInterval(timer))

const elapsed = computed(() => {
  if (!props.timing) return null
  const end = props.timing.finishedAt ?? (props.active ? now.value : null)
  return end === null ? null : Math.max(0, end - props.timing.startedAt)
})
</script>

<template>
  <div class="turn-thinking" :data-thinking="active ? 'active' : 'finished'">
    <button
      type="button"
      class="thinking-head"
      :aria-controls="bodyId"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <Brain :size="15" aria-hidden="true" />
      <span>{{ active ? '正在思考' : '已思考' }}</span>
      <time v-if="elapsed !== null" :datetime="`PT${(elapsed / 1000).toFixed(1)}S`">
        {{ formatDuration(elapsed) }}
      </time>
      <ChevronRight :size="13" class="thinking-chevron" aria-hidden="true" />
    </button>
    <div :id="bodyId">
      <Transition name="thought">
        <div v-if="expanded" class="thinking-body">
          <MarkdownRenderer :content="text" />
        </div>
      </Transition>
    </div>
  </div>
</template>

<style scoped>
.turn-thinking {
  min-width: 0;
  margin: 2px 0;
}
.thinking-head {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 6px;
  margin-left: -6px;
  min-height: 26px;
  color: var(--ui-muted);
  font: inherit;
  font-size: 13px;
  text-align: left;
  border: 0;
  border-radius: 5px;
  background: transparent;
  cursor: pointer;
}
.thinking-head:hover {
  background: var(--ui-hover);
  color: var(--ui-text);
}
.thinking-head time {
  font-variant-numeric: tabular-nums;
}
.thinking-chevron {
  transition: transform 160ms cubic-bezier(0.23, 1, 0.32, 1);
}
.thinking-head[aria-expanded='true'] .thinking-chevron {
  transform: rotate(90deg);
}
.thinking-body {
  margin: 3px 0 8px 7px;
  padding: 3px 0 3px 12px;
  border-inline-start: 1px solid var(--ui-border);
  color: var(--ui-muted);
  font-size: 14px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.thinking-body :deep(.markdown-body) {
  color: inherit;
  font-size: inherit;
  line-height: inherit;
}
.thinking-body :deep(.markdown-body > :first-child) {
  margin-top: 0;
}
.thinking-body :deep(.markdown-body > :last-child) {
  margin-bottom: 0;
}
.thought-enter-active {
  transition: opacity 160ms cubic-bezier(0.23, 1, 0.32, 1);
}
.thought-enter-from {
  opacity: 0;
}
@media (prefers-reduced-motion: reduce) {
  .thinking-chevron {
    transition: none;
  }
}
</style>
