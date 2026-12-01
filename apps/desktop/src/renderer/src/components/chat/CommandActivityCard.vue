<script setup lang="ts">
import { LoaderCircle, Terminal } from '@lucide/vue'
import type { TerminalJob } from '../../stores/terminalJobs'

defineProps<{
  job: TerminalJob
}>()

const emit = defineEmits<{
  open: [jobId: string]
}>()
</script>

<template>
  <article class="command-activity-card">
    <button
      type="button"
      class="command-card-header"
      :aria-label="`当前正在执行命令：${job.commandPreview}`"
      @click="emit('open', job.id)"
    >
      <span class="command-card-icon" aria-hidden="true">
        <LoaderCircle class="spin" :size="15" />
      </span>
      <span class="command-card-title">
        <strong>Thinking · 执行命令</strong>
        <code :title="job.commandPreview">{{ job.commandPreview }}</code>
      </span>
      <small v-if="job.cwdRelative" class="command-card-cwd" :title="job.cwdRelative">
        {{ job.cwdRelative }}
      </small>
      <Terminal :size="15" aria-hidden="true" />
    </button>
  </article>
</template>

<style scoped>
.command-activity-card {
  overflow: hidden;
  margin: 6px 0 10px;
  border: 1px dashed rgba(var(--ui-accent-rgb), 0.34);
  border-radius: 10px;
  background: rgba(var(--ui-accent-rgb), 0.055);
  color: var(--text-primary, var(--ui-text));
}

.command-card-header {
  display: grid;
  width: 100%;
  grid-template-columns: auto minmax(0, 1fr) minmax(0, auto) auto;
  align-items: center;
  gap: 9px;
  padding: 9px 12px;
  border: 0;
  background: transparent;
  color: inherit;
  text-align: left;
  cursor: pointer;
}

.command-card-header:hover {
  background: rgba(var(--ui-accent-rgb), 0.07);
}

.command-card-icon {
  display: grid;
  width: 24px;
  height: 24px;
  place-items: center;
  border-radius: 7px;
  background: rgba(var(--ui-accent-rgb), 0.14);
  color: var(--ui-accent);
}

.command-card-title {
  display: grid;
  min-width: 0;
  gap: 3px;
}

.command-card-title strong {
  color: var(--text-secondary, var(--ui-muted));
  font-size: 12px;
  font-weight: 600;
}

.command-card-title code {
  overflow: hidden;
  color: var(--text-primary, var(--ui-text));
  font:
    12px/1.35 ui-monospace,
    SFMono-Regular,
    Menlo,
    monospace;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.command-card-cwd {
  max-width: 180px;
  overflow: hidden;
  color: var(--text-tertiary, var(--ui-subtle));
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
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
