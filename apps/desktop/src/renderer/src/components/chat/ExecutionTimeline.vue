<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Check, ChevronDown, FileDiff, LoaderCircle, Terminal, TriangleAlert } from '@lucide/vue'
import { useChatStore } from '../../stores/chat'
import { useTerminalJobsStore } from '../../stores/terminalJobs'
import { useExtensionsStore } from '../../stores/extensions'
import { useFileChangesStore } from '../../stores/fileChanges'

const emit = defineEmits<{ changes: [] }>()
const chat = useChatStore()
const terminal = useTerminalJobsStore()
const extensions = useExtensionsStore()
const changes = useFileChangesStore()
const expanded = ref<Record<string, boolean>>({})
const previousPending = new Map<string, boolean>()
const rows = computed(() =>
  chat.activeAgentRuns
    .map((run) => {
      const files = chat.activeFileToolActivities.filter((item) => item.runId === run.id)
      const jobs = terminal.jobs.filter((item) => item.runId === run.id)
      const activities = (
        extensions.activitiesByConversation[chat.activeConversationId] ?? []
      ).filter((item) => item.runId === run.id)
      const count = run.loop?.workSteps ?? files.length + jobs.length + activities.length
      const pending = !['completed', 'failed', 'cancelled', 'interrupted'].includes(run.status)
      const duration = run.loop
        ? run.loop.activeMs + run.loop.waitMs
        : run.finishedAt && run.createdAt
          ? Math.max(0, run.finishedAt - run.createdAt)
          : null
      const label = {
        completed: '已完成',
        failed: '执行失败',
        cancelled: '已停止',
        interrupted: '已中断',
        running: '正在执行',
        waiting_approval: '等待审批',
        waiting_host: '等待操作'
      }[run.status]
      const statusLabel = (status: string): string =>
        ({
          running: '执行中',
          completed: '已完成',
          succeeded: '已完成',
          failed: '失败',
          killed: '已停止',
          interrupted: '已中断',
          degraded: '不可用'
        })[status] || status
      const steps = [
        ...files.map((file) => ({
          id: file.id,
          kind: 'file',
          title: { read_file: '读取文件', write_file: '写入文件', edit_file: '编辑文件' }[
            file.toolName
          ],
          detail: file.relativePath,
          status: statusLabel(file.status),
          error: file.error || '',
          at: file.updatedAt,
          path: file.relativePath,
          jobId: ''
        })),
        ...jobs.map((job) => ({
          id: job.id,
          kind: 'command',
          title: '终端命令',
          detail: job.commandPreview,
          status: statusLabel(job.status),
          error: '',
          at: job.startedAt || job.createdAt,
          path: '',
          jobId: job.id
        })),
        ...activities.map((activity) => ({
          id: activity.id,
          kind: 'extension',
          title: activity.name,
          detail: activity.detail,
          status: statusLabel(activity.status),
          error: '',
          at: activity.updatedAt,
          path: '',
          jobId: ''
        }))
      ].sort((a, b) => a.at - b.at)
      return { run, files, jobs, activities, steps, count, pending, duration, label }
    })
    .filter((row) => row.count || row.files.length || row.jobs.length || row.activities.length)
    .slice(0, 20)
)
watch(
  () => chat.activeConversationId,
  () => {
    expanded.value = {}
    previousPending.clear()
  }
)
watch(
  rows,
  (values) => {
    for (const item of values) {
      if (!item.pending && previousPending.get(item.run.id) !== false)
        expanded.value[item.run.id] = false
      previousPending.set(item.run.id, item.pending)
    }
  },
  { immediate: true }
)
function durationText(value: number): string {
  const seconds = Math.round(value / 1000)
  return seconds < 60 ? `${seconds} 秒` : `${Math.floor(seconds / 60)} 分 ${seconds % 60} 秒`
}
function showChanges(path: string): void {
  changes.focusPath = path
  emit('changes')
}
</script>

<template>
  <section v-if="rows.length" class="execution-timelines" aria-label="任务执行步骤">
    <article v-for="item in rows" :key="item.run.id" class="execution-timeline">
      <button
        class="timeline-summary"
        type="button"
        :aria-expanded="Boolean(expanded[item.run.id])"
        @click="expanded[item.run.id] = !expanded[item.run.id]"
      >
        <LoaderCircle v-if="item.pending" :size="13" class="spin" /><Check
          v-else-if="item.run.status === 'completed'"
          :size="13"
        /><TriangleAlert v-else :size="13" />
        <span
          >{{ item.label
          }}<template v-if="item.duration !== null"
            >，用时 {{ durationText(item.duration) }}</template
          >
          · {{ item.count }} 步</span
        >
        <ChevronDown :size="13" :class="{ rotated: expanded[item.run.id] }" />
      </button>
      <div v-if="expanded[item.run.id]" class="timeline-steps">
        <component
          :is="step.path || step.jobId ? 'button' : 'div'"
          v-for="step in item.steps"
          :key="step.id"
          class="timeline-step"
          :type="step.path || step.jobId ? 'button' : undefined"
          @click="
            step.path
              ? showChanges(step.path)
              : step.jobId
                ? terminal.openJob(step.jobId)
                : undefined
          "
        >
          <FileDiff v-if="step.kind === 'file'" :size="14" /><Terminal
            v-else-if="step.kind === 'command'"
            :size="14"
          /><span v-else class="step-dot" />
          <span
            ><strong>{{ step.title }}</strong
            ><code>{{ step.detail }}</code
            ><small v-if="step.error">{{ step.error }}</small></span
          ><small>{{ step.status }}</small>
        </component>
        <p v-if="!item.files.length && !item.jobs.length && !item.activities.length">
          历史记录未包含逐步详情，以上步数来自服务端运行状态。
        </p>
      </div>
    </article>
  </section>
</template>

<style scoped>
.execution-timelines {
  display: grid;
  gap: 3px;
  width: 100%;
  min-width: 0;
}
.timeline-summary {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 7px;
  border: 0;
  background: transparent;
  color: var(--ui-subtle);
  padding: 7px 0;
  cursor: pointer;
  font-size: 11px;
  text-align: left;
}
.timeline-summary:hover {
  color: var(--ui-text);
}
.timeline-summary span {
  flex: 1;
}
.rotated {
  transform: rotate(180deg);
}
.timeline-steps {
  margin: 0 0 8px 6px;
  border-left: 1px solid var(--ui-border);
  padding-left: 13px;
  display: grid;
  gap: 3px;
}
.timeline-step {
  display: flex;
  width: 100%;
  gap: 8px;
  text-align: left;
  align-items: start;
  border: 0;
  padding: 7px;
  border-radius: 6px;
  background: none;
  color: var(--ui-muted);
  font: inherit;
  font-size: 11px;
}
button.timeline-step {
  cursor: pointer;
}
button.timeline-step:hover {
  background: var(--ui-hover);
}
.timeline-step > span {
  min-width: 0;
  flex: 1;
  display: grid;
  gap: 4px;
}
.timeline-step strong {
  font-weight: 500;
}
.timeline-step code {
  font-size: 10px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.timeline-step small,
.timeline-steps p {
  color: var(--ui-subtle);
  font-size: 10px;
}
.step-dot {
  max-width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--ui-subtle);
  margin: 5px;
}
.spin {
  animation: spin 1s linear infinite;
}
@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
