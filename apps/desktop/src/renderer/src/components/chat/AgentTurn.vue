<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ChevronRight } from '@lucide/vue'
import { formatDuration, formatElapsed, type TurnItem } from '../../lib/agentTurn'
import type { AgentRun } from '../../stores/chat'
import MarkdownRenderer from './MarkdownRenderer.vue'
import TurnActivity from './TurnActivity.vue'

// 一轮回复的过程区：标题行概括状态，完成后默认收起。最后一段正文由消息自身显示。
const props = defineProps<{
  run?: AgentRun | null
  process: TurnItem[]
  steps: number
  live: boolean
  missingReply?: boolean
}>()
const emit = defineEmits<{ changes: [] }>()

const outcome = computed(() => {
  const status = props.run?.status
  if (status === 'failed') return 'failed'
  if (status === 'cancelled' || status === 'interrupted') return 'stopped'
  return 'completed'
})
const thinkingOnly = computed(
  () =>
    props.process.length === 1 &&
    props.process[0].type === 'activity' &&
    props.process[0].blocks.every((block) => block.type === 'thinking')
)
const collapsible = computed(
  () => !props.live && outcome.value === 'completed' && !thinkingOnly.value
)
const open = ref(false)
const showProcess = computed(() => !collapsible.value || open.value)

const now = ref(Date.now())
let timer: number | undefined
watch(
  () => props.live,
  (live) => {
    window.clearInterval(timer)
    timer = undefined
    if (!live) return
    now.value = Date.now()
    timer = window.setInterval(() => (now.value = Date.now()), 1000)
  },
  { immediate: true }
)
onBeforeUnmount(() => window.clearInterval(timer))

const title = computed(() => {
  if (props.live) return '正在执行任务'
  if (outcome.value === 'failed') return '运行失败'
  if (outcome.value === 'stopped') return '已停止'
  if (props.run?.status === 'paused') return '已暂停'
  const start = props.run?.createdAt
  const end = props.run?.finishedAt
  const duration = start && end ? formatDuration(end - start) : ''
  return duration ? `已完成，用时 ${duration}` : '已完成'
})
const stepText = computed(() => {
  if (props.live) return props.steps > 0 ? `· 已完成 ${props.steps} 步` : ''
  return props.steps > 1 ? `· ${props.steps} 步` : ''
})
const elapsedText = computed(() => {
  if (!props.live || !props.run?.createdAt) return ''
  const elapsed = formatElapsed(now.value - props.run.createdAt)
  return elapsed ? `· 持续 ${elapsed}` : ''
})
const lastIndex = computed(() => props.process.length - 1)
const hasFileChanges = computed(() =>
  (props.run?.steps ?? []).some((step) => ['write_file', 'edit_file'].includes(step.toolName))
)
</script>

<template>
  <section class="agent-turn" :class="`outcome-${outcome}`" aria-label="本轮执行过程">
    <button
      type="button"
      class="turn-head"
      :class="{ collapsible }"
      :aria-expanded="collapsible ? open : undefined"
      :disabled="!collapsible"
      @click="open = !open"
    >
      <span class="turn-title">{{ title }}</span>
      <span v-if="stepText" class="turn-meta">{{ stepText }}</span>
      <span v-if="elapsedText" class="turn-meta">{{ elapsedText }}</span>
      <ChevronRight v-if="collapsible" class="turn-chevron" :class="{ open }" :size="14" />
    </button>
    <p v-if="missingReply" class="turn-reply-notice">本轮没有已保存的回复。</p>
    <div v-if="showProcess" class="turn-process">
      <template v-for="(item, index) in process" :key="index">
        <div
          v-if="item.type === 'text'"
          class="turn-text"
          data-quote-source="message"
          data-quote-label="Agent 回复"
        >
          <MarkdownRenderer :content="item.text" />
        </div>
        <TurnActivity
          v-else
          :blocks="item.blocks"
          :active="live && index === lastIndex"
          :live="live"
        />
      </template>
      <TurnActivity
        v-if="live && (!process.length || process[lastIndex].type === 'text')"
        :blocks="[]"
        :active="true"
        :live="true"
      />
      <button
        v-if="hasFileChanges && !live"
        type="button"
        class="turn-changes"
        @click="emit('changes')"
      >
        查看文件改动
      </button>
    </div>
  </section>
</template>

<style scoped>
.agent-turn {
  width: 100%;
  min-width: 0;
  margin-bottom: 10px;
  font-size: 15px;
}
.turn-reply-notice {
  margin: 6px 0 0;
  color: var(--ui-muted);
}
.turn-head {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-width: 0;
  padding: 0 0 8px;
  border: 0;
  border-bottom: 1px solid rgba(var(--ui-text-rgb), 0.08);
  border-radius: 0;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
  font: inherit;
  text-align: left;
  cursor: default;
  transition: color 150ms ease;
}
.turn-head.collapsible {
  cursor: pointer;
}
.turn-head.collapsible:hover {
  color: rgba(var(--ui-text-rgb), 0.75);
}
.outcome-failed .turn-title {
  color: var(--ui-danger);
}
.turn-meta {
  flex-shrink: 0;
  color: rgba(var(--ui-text-rgb), 0.35);
  font-variant-numeric: tabular-nums;
}
.turn-chevron {
  flex-shrink: 0;
  color: rgba(var(--ui-text-rgb), 0.35);
  opacity: 0;
  transition:
    opacity 150ms ease,
    transform 150ms ease;
}
.turn-head:hover .turn-chevron,
.turn-head:focus-visible .turn-chevron,
.turn-chevron.open {
  opacity: 1;
}
.turn-chevron.open {
  transform: rotate(90deg);
}
.turn-process {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 8px;
}
.turn-text {
  padding: 2px 0;
}
.turn-changes {
  align-self: flex-start;
  margin-top: 4px;
  padding: 4px 8px;
  border: 1px solid var(--ui-border);
  border-radius: 6px;
  background: transparent;
  color: rgba(var(--ui-text-rgb), 0.6);
  font-size: 12px;
  cursor: pointer;
}
.turn-changes:hover {
  color: var(--ui-text);
}
</style>
