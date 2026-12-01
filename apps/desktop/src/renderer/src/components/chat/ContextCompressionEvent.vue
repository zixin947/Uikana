<script setup lang="ts">
import { ArrowRight, Layers3 } from '@lucide/vue'
import { computed } from 'vue'
import type { ContextTimelineEventOut } from '../../stores/contextCompression'

const props = defineProps<{ event: ContextTimelineEventOut }>()

const triggerLabel = computed(() => {
  const labels = {
    auto_threshold: '自动阈值',
    auto_time: '自动定时',
    stage_change: '阶段变化',
    manual: '手动命令'
  }
  return labels[props.event.trigger]
})

const strategyLabel = computed(() => {
  const labels = {
    hierarchical: '分层摘要',
    sliding_window: '滑动窗口',
    hybrid: '混合策略'
  }
  return labels[props.event.strategy]
})

const strengthLabel = computed(() =>
  props.event.strength === 'aggressive' ? '强化压缩' : '标准压缩'
)
const compressionRatio = computed(
  () => `${Math.max(0, Math.min(100, props.event.compressionRatio * 100)).toFixed(1)}%`
)

function formatTokens(value: number): string {
  return Math.max(0, value).toLocaleString('zh-CN')
}
</script>

<template>
  <section class="compression-event" aria-label="上下文压缩事件">
    <span class="event-icon" aria-hidden="true"><Layers3 :size="16" /></span>
    <div class="event-copy">
      <strong>上下文已压缩</strong>
      <span>{{ triggerLabel }} · {{ strategyLabel }} · {{ strengthLabel }}</span>
    </div>
    <div class="event-metrics" aria-label="压缩统计">
      <span>{{ formatTokens(event.tokensBefore) }}</span>
      <ArrowRight :size="13" aria-hidden="true" />
      <span>{{ formatTokens(event.tokensAfter) }} tokens</span>
      <b>压缩率 {{ compressionRatio }}</b>
    </div>
  </section>
</template>

<style scoped>
.compression-event {
  display: grid;
  width: min(720px, calc(100% - 36px));
  min-width: 0;
  grid-template-columns: 32px minmax(0, 1fr) auto;
  align-items: center;
  align-self: center;
  gap: 10px;
  border-top: 1px solid rgba(var(--ui-info-rgb), 0.2);
  border-bottom: 1px solid rgba(var(--ui-info-rgb), 0.14);
  color: var(--ui-info);
  padding: 9px 4px;
}

.event-icon {
  display: grid;
  width: 32px;
  height: 32px;
  place-items: center;
  border-radius: 8px;
  background: rgba(var(--ui-info-rgb), 0.12);
  color: var(--ui-info);
}

.event-copy {
  display: grid;
  min-width: 0;
  gap: 2px;
}

.event-copy strong {
  color: var(--ui-text);
  font-size: 12px;
}

.event-copy span {
  overflow: hidden;
  color: var(--ui-info);
  font-size: 10px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.event-metrics {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 5px;
  color: var(--ui-info);
  font-size: 10px;
  white-space: nowrap;
}

.event-metrics b {
  margin-left: 4px;
  color: var(--ui-text);
  font-weight: 750;
}

@media (max-width: 680px) {
  .compression-event {
    width: 100%;
    grid-template-columns: 32px minmax(0, 1fr);
  }

  .event-metrics {
    grid-column: 2;
    justify-content: flex-start;
    flex-wrap: wrap;
    white-space: normal;
  }
}
</style>
