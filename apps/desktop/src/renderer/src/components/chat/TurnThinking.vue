<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import { Brain, ChevronDown, ChevronUp } from '@lucide/vue'
import MarkdownRenderer from './MarkdownRenderer.vue'

// 思考块：虚线框，超过四行时折叠，可展开全文。
const props = defineProps<{ text: string }>()

const body = ref<HTMLElement | null>(null)
const expanded = ref(false)
const overflowing = ref(false)

function measure(): void {
  const element = body.value
  if (!element) return
  const lineHeight = parseFloat(getComputedStyle(element).lineHeight) || 22
  overflowing.value = element.scrollHeight > lineHeight * 4 + 10
}

onMounted(measure)
watch(
  () => props.text,
  () => void nextTick(measure)
)
</script>

<template>
  <div class="turn-thinking">
    <div class="thinking-head"><Brain :size="16" /><span>Thinking</span></div>
    <div class="thinking-box">
      <div ref="body" class="thinking-body" :class="{ clamped: overflowing && !expanded }">
        <MarkdownRenderer :content="text" />
      </div>
      <button
        v-if="overflowing"
        type="button"
        class="thinking-toggle"
        @click="expanded = !expanded"
      >
        <ChevronUp v-if="expanded" :size="12" /><ChevronDown v-else :size="12" />
        {{ expanded ? '收起' : '展开思考' }}
      </button>
    </div>
  </div>
</template>

<style scoped>
.turn-thinking {
  margin-bottom: 12px;
}
.thinking-head {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 6px;
  color: rgba(var(--ui-text-rgb), 0.55);
  font-size: 15px;
  letter-spacing: 0.05em;
  text-transform: uppercase;
}
.thinking-box {
  position: relative;
  padding: 10px 14px;
  border-radius: 8px;
  background-color: rgba(var(--ui-text-rgb), 0.04);
  /* 用圆角虚线边框区分过程与回复正文。 */
  background-image: url("data:image/svg+xml,%3csvg width='100%25' height='100%25' xmlns='http://www.w3.org/2000/svg'%3e%3crect width='100%25' height='100%25' fill='none' rx='8' ry='8' stroke='rgba(128,128,128,0.5)' stroke-width='1.5' stroke-dasharray='8%2c 6' stroke-linecap='round'/%3e%3c/svg%3e");
}
.thinking-body {
  overflow: hidden;
  color: rgba(var(--ui-text-rgb), 0.9);
  font-size: 15px;
  line-height: 1.625;
}
.thinking-body.clamped {
  max-height: 5.6em;
}
.thinking-body :deep(.markdown-body) {
  font-size: inherit;
  line-height: inherit;
}
.thinking-body :deep(.markdown-body > :first-child) {
  margin-top: 0;
}
.thinking-body :deep(.markdown-body > :last-child) {
  margin-bottom: 0;
}
.thinking-body :deep(strong),
.thinking-body :deep(b) {
  font-weight: 400;
}
.thinking-toggle {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-top: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.35);
  font-size: 12px;
  cursor: pointer;
}
.thinking-toggle:hover {
  color: rgba(var(--ui-text-rgb), 0.55);
}
</style>
