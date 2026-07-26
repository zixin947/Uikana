<script setup lang="ts">
import { Check, CircleStop, Clock, LoaderCircle, Terminal, X } from '@lucide/vue'
import { computed } from 'vue'
import type { TerminalJob, TerminalJobStatus } from '../../stores/terminalJobs'

const props = defineProps<{
  job: TerminalJob
}>()

const emit = defineEmits<{
  open: [jobId: string]
}>()

const statusLabel = computed(() => {
  const labels: Record<TerminalJobStatus, string> = {
    running: '运行中',
    succeeded: '已完成',
    failed: '执行失败',
    killed: '已终止',
    interrupted: '已中断'
  }
  return labels[props.job.status]
})

const durationLabel = computed(() => {
  const duration = props.job.durationMs
  if (duration === null) return props.job.status === 'running' ? '正在计时' : '耗时未知'
  if (duration < 1000) return `${duration} ms`
  const seconds = duration / 1000
  return seconds < 60
    ? `${seconds.toFixed(seconds < 10 ? 1 : 0)} 秒`
    : `${Math.floor(seconds / 60)} 分 ${Math.floor(seconds % 60)} 秒`
})

const outputPreview = computed(() => props.job.output || '等待命令输出…')
</script>

<template>
  <article class="command-activity-card" :class="`status-${job.status}`">
    <button type="button" class="command-card-header" @click="emit('open', job.id)">
      <span class="command-card-icon" aria-hidden="true">
        <LoaderCircle v-if="job.status === 'running'" class="spin" :size="16" />
        <Check v-else-if="job.status === 'succeeded'" :size="16" />
        <CircleStop
          v-else-if="job.status === 'killed' || job.status === 'interrupted'"
          :size="16"
        />
        <X v-else :size="16" />
      </span>
      <span class="command-card-title">
        <strong>执行命令</strong>
        <code :title="job.commandPreview">{{ job.commandPreview }}</code>
      </span>
      <span class="command-card-meta">
        <span>{{ statusLabel }}</span>
        <small><Clock :size="12" />{{ durationLabel }}</small>
        <small v-if="job.exitCode !== null">退出码 {{ job.exitCode }}</small>
      </span>
      <Terminal :size="15" aria-hidden="true" />
    </button>

    <pre class="command-card-output" tabindex="0">{{ outputPreview }}</pre>
  </article>
</template>

<style scoped>
.command-activity-card {
  overflow: hidden;
  margin: 8px 0 12px;
  border: 1px solid rgba(177, 143, 78, 0.28);
  border-radius: 12px;
  background: rgba(18, 20, 25, 0.92);
  color: #e9e0d0;
}

.command-activity-card.status-succeeded {
  border-color: rgba(82, 169, 119, 0.35);
}

.command-activity-card.status-failed {
  border-color: rgba(210, 93, 83, 0.42);
}

.command-card-header {
  display: grid;
  width: 100%;
  grid-template-columns: auto minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.command-card-header:hover {
  background: rgba(255, 255, 255, 0.035);
}

.command-card-icon {
  display: grid;
  width: 28px;
  height: 28px;
  place-items: center;
  border-radius: 8px;
  background: rgba(177, 143, 78, 0.14);
  color: #d8b76f;
}

.status-succeeded .command-card-icon {
  color: #70c894;
}

.status-failed .command-card-icon {
  color: #ef8278;
}

.command-card-title {
  display: grid;
  min-width: 0;
  gap: 3px;
}

.command-card-title strong {
  font-size: 13px;
}

.command-card-title code {
  overflow: hidden;
  color: #b8b0a4;
  font:
    12px/1.35 ui-monospace,
    SFMono-Regular,
    Menlo,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.command-card-meta {
  display: grid;
  justify-items: end;
  gap: 2px;
  color: #c9c0b3;
  font-size: 11px;
}

.command-card-meta small {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #8f887e;
}

.command-card-output {
  max-height: 150px;
  overflow: auto;
  margin: 0;
  padding: 10px 12px;
  border-top: 1px solid rgba(255, 255, 255, 0.06);
  background: #0d0f13;
  color: #cfd4dc;
  font:
    12px/1.5 ui-monospace,
    SFMono-Regular,
    Menlo,
    monospace;
  user-select: text;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}

.spin {
  animation: command-spin 0.9s linear infinite;
}

@keyframes command-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
